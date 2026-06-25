"""
nginx_ingest.py — Ingest the nginx API-gateway access log into the ops system.

The DUX acquiring platform's edge is an nginx load-balancer fronting every
service (saleservice, upiservice, TMS, …). Its access log is the HTTP-layer
truth: per-request status, upstream pod, and latency — signal the application
logs (ops_logs) and outcome tables don't carry.

This script parses access.log-YYYYMMDD (combined + upstream-timing format) and
populates TWO things:

  1. ops_logs  (source='nginx')  — NOTABLE events only, so the agent can query
     them via the existing search_logs tool exactly like any other source:
        • 5xx (upstream errors / overload)          → level ERROR
        • 499 (client closed — gave up waiting)      → level ERROR
        • 408 (request timeout)                      → level ERROR
        • slow 2xx (request_time > SLOW_SEC)         → level WARN
        • 403 WAF blocks (sampled)                   → level WARN, component=WAF
     Each row carries the structured detail in context jsonb (status, method,
     path, upstream, request_time).  The 3.9M ordinary 200s are NOT ingested as
     log lines — they live in the metrics table instead.

  2. ops_nginx_metrics — per (hour × service × endpoint × upstream_port)
     aggregates: request count, 2xx/4xx/5xx/499 counts, error rate, and
     p50/p95/p99/max request latency.  This is what get_api_metrics reads, and
     what the LB topology nodes point at via metrics_table.

nginx log format (confirmed against the real file):
  $remote_addr - - [$time_local] "$method $path $proto" $status $bytes
  "$referer" "$user_agent" "$xff" $server_port . $upstream_addr $upstream_status
  $upstream_connect_time $upstream_header_time $request_time

Run from project root:
    python Seed_scripts/nginx_ingest.py [path/to/access.log]
"""
from __future__ import annotations

import os
import re
import sys
import json
import datetime as dt
from array import array
from collections import defaultdict

import numpy as np
from sqlalchemy import create_engine, text

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://postgres:postgres@localhost:5432/duxiq_local",
)
DEFAULT_LOG = os.path.join(os.path.dirname(__file__), "..", "access.log-20260608_1")
LOG_PATH = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_LOG

SLOW_SEC      = 3.0      # 2xx slower than this is logged as a WARN
WAF_SAMPLE    = 400      # cap on 403/WAF rows ingested (they're high-volume + uniform)
SLOW_CAP      = 2500     # cap on slow-2xx rows
ENV           = "production"

# ── Line parser ──────────────────────────────────────────────────────────────
LINE_RE = re.compile(
    r'^(?P<ip>\S+) \S+ \S+ \[(?P<ts>[^\]]+)\] '
    r'"(?P<method>[A-Z]+) (?P<path>[^ "]*)[^"]*" '
    r'(?P<status>\d{3}) (?P<bytes>\d+) '
    r'"[^"]*" "(?P<ua>[^"]*)" "[^"]*" '
    r'(?P<server_port>\d+) \S+ (?P<rest>.*)$'
)
UPSTREAM_RE = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}:\d+$')


def parse_line(line: str):
    m = LINE_RE.match(line)
    if not m:
        return None
    g = m.groupdict()
    # ts: "07/Jun/2026:00:00:44 +0530"
    try:
        ts = dt.datetime.strptime(g["ts"], "%d/%b/%Y:%H:%M:%S %z")
    except ValueError:
        return None
    try:
        status = int(g["status"])
    except ValueError:
        return None

    # trailing: "<upstream_addr> <upstream_status> <connect> <header> <request_time>"
    toks = g["rest"].split()
    upstream_addr = toks[0] if toks and UPSTREAM_RE.match(toks[0]) else None
    upstream_port = upstream_addr.split(":")[1] if upstream_addr else None

    def _f(tok):
        try:
            return float(tok)
        except (ValueError, TypeError):
            return None

    request_time = _f(toks[-1]) if toks else None
    upstream_time = _f(toks[-2]) if len(toks) >= 2 else None

    # Strip query string: base64 ?req=… payloads are per-request noise and blow
    # up endpoint cardinality (and column width). The path template is what matters.
    path = g["path"].split("?", 1)[0]
    if len(path) > 200:
        path = path[:200]
    service = path[1:].split("/")[0].lower() if path.startswith("/") and len(path) > 1 else None

    return {
        "ts": ts, "ip": g["ip"], "method": g["method"], "path": path,
        "status": status, "ua": g["ua"], "lb_port": g["server_port"],
        "upstream_addr": upstream_addr, "upstream_port": upstream_port,
        "request_time": request_time, "upstream_time": upstream_time,
        "service": service,
    }


def classify(rec) -> tuple[str | None, str | None]:
    """Return (level, component) for a log-worthy event, or (None, None) to skip."""
    s = rec["status"]
    svc = rec["service"]
    if s >= 500:
        return "ERROR", (svc or "nginx")
    if s == 499:
        return "ERROR", (svc or "nginx")
    if s == 408:
        return "ERROR", (svc or "nginx")
    if s == 403:
        return "WARN", "WAF"
    if s == 429:
        return "WARN", "RateLimiter"
    if 200 <= s < 300 and (rec["request_time"] or 0) > SLOW_SEC:
        return "WARN", (svc or "nginx")
    return None, None


def build_message(rec, component) -> str:
    rt = rec["request_time"]
    rt_s = f"{rt:.3f}s" if rt is not None else "?"
    up = rec["upstream_addr"] or "-"
    base = f"{rec['status']} {rec['method']} {rec['path']} → upstream {up} (req {rt_s})"
    if component == "WAF":
        return f"WAF blocked: {rec['method']} {rec['path']} from {rec['ip']} → {rec['status']}"
    if rec["status"] >= 500:
        return f"Upstream {rec['status']} on {rec['path']} — pod {up}, req {rt_s}"
    if rec["status"] == 499:
        return f"Client closed connection (499) on {rec['path']} after {rt_s} — pod {up}"
    if rec["status"] == 408:
        return f"Request timeout (408) on {rec['path']} — pod {up}"
    return f"Slow {rec['status']} on {rec['path']} — {rt_s} (pod {up})"


def main() -> None:
    path = os.path.abspath(LOG_PATH)
    if not os.path.exists(path):
        raise SystemExit(f"✗ access log not found: {path}")
    print(f"Reading {path}  ({os.path.getsize(path)/1e6:.0f} MB)…")

    engine = create_engine(DATABASE_URL)

    # ── Accumulators ──────────────────────────────────────────────────────
    log_rows: list[dict] = []         # rows destined for ops_logs (source='nginx')
    waf_count = 0
    slow_count = 0

    # metrics keyed by (hour_iso, service, endpoint, upstream_port)
    m_count: dict = defaultdict(int)
    m_2xx: dict = defaultdict(int)
    m_4xx: dict = defaultdict(int)
    m_5xx: dict = defaultdict(int)
    m_499: dict = defaultdict(int)
    m_rt:  dict = defaultdict(lambda: array("d"))   # request_time samples (sec)
    m_up_sum: dict = defaultdict(float)             # sum of upstream_time
    m_up_n:  dict = defaultdict(int)

    n = 0
    skipped = 0
    with open(path, "r", errors="replace") as fh:
        for line in fh:
            n += 1
            if n % 1_000_000 == 0:
                print(f"  …{n:,} lines  (log rows so far: {len(log_rows):,})")
            rec = parse_line(line)
            if rec is None:
                skipped += 1
                continue

            # ── Metrics: only real service paths. Skip CONNECT/probe noise and
            #    static-asset scans (favicon.ico, robots.txt, *.png) — a service
            #    segment never contains a file extension. ──
            svc = rec["service"]
            if svc and rec["upstream_port"] and "." not in svc:
                hour = rec["ts"].replace(minute=0, second=0, microsecond=0)
                key = (hour.isoformat(), svc, rec["path"], rec["upstream_port"])
                m_count[key] += 1
                s = rec["status"]
                if 200 <= s < 300:   m_2xx[key] += 1
                elif 400 <= s < 500: m_4xx[key] += 1
                elif s >= 500:       m_5xx[key] += 1
                if s == 499:         m_499[key] += 1
                if rec["request_time"] is not None:
                    m_rt[key].append(rec["request_time"])
                if rec["upstream_time"] is not None:
                    m_up_sum[key] += rec["upstream_time"]
                    m_up_n[key] += 1

            # ── Notable events → ops_logs ───────────────────────────────────
            level, component = classify(rec)
            if level is None:
                continue
            if component == "WAF":
                waf_count += 1
                if waf_count > WAF_SAMPLE:
                    continue
            if level == "WARN" and component != "WAF":   # slow 2xx
                slow_count += 1
                if slow_count > SLOW_CAP:
                    continue

            log_rows.append({
                "ts": rec["ts"], "level": level, "component": component,
                "message": build_message(rec, component),
                "context": json.dumps({
                    "method": rec["method"], "path": rec["path"], "status": rec["status"],
                    "upstream_addr": rec["upstream_addr"], "upstream_port": rec["upstream_port"],
                    "lb_port": rec["lb_port"], "request_time_s": rec["request_time"],
                    "upstream_time_s": rec["upstream_time"], "client_ip": rec["ip"],
                    "user_agent": rec["ua"], "service": rec["service"],
                }),
            })

    print(f"Parsed {n:,} lines ({skipped:,} skipped). "
          f"Log rows: {len(log_rows):,} | metric buckets: {len(m_count):,}")

    # ── Write ops_logs (source='nginx') ───────────────────────────────────
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM ops_logs WHERE source = 'nginx'"))
        for r in log_rows:
            conn.execute(text("""
                INSERT INTO ops_logs
                  (ts, source, level, component, message, context, environment)
                VALUES (:ts, 'nginx', :level, :component, :message,
                        CAST(:context AS jsonb), :env)
            """), {**r, "env": ENV})
    print(f"✓ ops_logs: +{len(log_rows):,} nginx rows")

    # ── Build + write ops_nginx_metrics ───────────────────────────────────
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS ops_nginx_metrics CASCADE"))
        conn.execute(text("""
            CREATE TABLE ops_nginx_metrics (
                id              SERIAL PRIMARY KEY,
                bucket_hour     TIMESTAMPTZ NOT NULL,
                service         VARCHAR(60) NOT NULL,
                endpoint        VARCHAR(200) NOT NULL,
                upstream_port   VARCHAR(10),
                req_count       INT NOT NULL,
                c2xx            INT DEFAULT 0,
                c4xx            INT DEFAULT 0,
                c5xx            INT DEFAULT 0,
                c499            INT DEFAULT 0,
                error_rate_pct  NUMERIC(6,3),
                p50_ms          NUMERIC(10,1),
                p95_ms          NUMERIC(10,1),
                p99_ms          NUMERIC(10,1),
                max_ms          NUMERIC(10,1),
                avg_upstream_ms NUMERIC(10,1)
            )
        """))
        conn.execute(text("CREATE INDEX idx_nginx_metrics_svc ON ops_nginx_metrics(service, bucket_hour)"))
        conn.execute(text("CREATE INDEX idx_nginx_metrics_ep ON ops_nginx_metrics(endpoint)"))

        written = 0
        for key, cnt in m_count.items():
            hour_iso, svc, endpoint, port = key
            rts = m_rt[key]
            if len(rts):
                arr = np.frombuffer(rts, dtype="d") * 1000.0   # → ms
                p50, p95, p99 = np.percentile(arr, [50, 95, 99])
                mx = float(arr.max())
            else:
                p50 = p95 = p99 = mx = None
            errs = m_4xx[key] + m_5xx[key] + m_499[key]
            err_rate = round(100.0 * errs / cnt, 3) if cnt else 0.0
            avg_up = round(1000.0 * m_up_sum[key] / m_up_n[key], 1) if m_up_n[key] else None
            conn.execute(text("""
                INSERT INTO ops_nginx_metrics
                  (bucket_hour, service, endpoint, upstream_port, req_count,
                   c2xx, c4xx, c5xx, c499, error_rate_pct,
                   p50_ms, p95_ms, p99_ms, max_ms, avg_upstream_ms)
                VALUES (:bh,:svc,:ep,:port,:cnt,:c2,:c4,:c5,:c499,:er,
                        :p50,:p95,:p99,:mx,:au)
            """), {
                "bh": hour_iso, "svc": svc, "ep": endpoint, "port": port, "cnt": cnt,
                "c2": m_2xx[key], "c4": m_4xx[key], "c5": m_5xx[key], "c499": m_499[key],
                "er": err_rate,
                "p50": round(float(p50), 1) if p50 is not None else None,
                "p95": round(float(p95), 1) if p95 is not None else None,
                "p99": round(float(p99), 1) if p99 is not None else None,
                "mx": round(mx, 1) if mx is not None else None,
                "au": avg_up,
            })
            written += 1
    print(f"✓ ops_nginx_metrics: {written:,} rows "
          f"({len({k[1] for k in m_count})} services, "
          f"{len({(k[1],k[2]) for k in m_count})} endpoints)")

    print("\n✅ nginx ingest complete.")


if __name__ == "__main__":
    main()
