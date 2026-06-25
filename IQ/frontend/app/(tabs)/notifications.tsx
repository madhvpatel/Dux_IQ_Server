import React, { useState, useCallback, useEffect } from 'react';
import {
  View, Text, TouchableOpacity, ScrollView, StyleSheet,
  ActivityIndicator, RefreshControl, Platform,
} from 'react-native';
import { SafeAreaView } from 'react-native-safe-area-context';
import { MaterialCommunityIcons } from '@expo/vector-icons';
import { Colors } from '../../src/constants/colors';
import { api, ProactiveCard } from '../../src/services/api';
import { useMerchant } from '../../src/context/MerchantContext';
import DuxIQChat from '../../src/components/DuxIQChat';

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function fmtRupees(n: number | null) {
  if (n == null || n <= 0) return null;
  if (n >= 100000) return '₹' + (n / 100000).toFixed(1) + 'L';
  if (n >= 1000) return '₹' + (n / 1000).toFixed(0) + 'K';
  return '₹' + Math.round(n).toLocaleString('en-IN');
}

function laneColor(lane: string): string {
  const map: Record<string, string> = {
    growth: '#7C3AED',
    payments: Colors.primary,
    settlement: Colors.success,
    disputes: Colors.danger,
    risk: Colors.warning,
    operations: '#3B82F6',
  };
  return map[lane.toLowerCase()] ?? Colors.primary;
}

function laneLabel(lane: string): string {
  const map: Record<string, string> = {
    growth: 'Growth',
    payments: 'Payments',
    settlement: 'Settlement',
    disputes: 'Disputes',
    risk: 'Risk',
    operations: 'Operations',
  };
  return map[lane.toLowerCase()] ?? lane;
}

function cardInitialPrompt(card: ProactiveCard): string {
  const raw = Array.isArray(card.actions) && card.actions.length > 0 ? card.actions[0] : null;
  if (raw) {
    const text = typeof raw === 'string' ? raw : ((raw as any).prompt || (raw as any).label || null);
    if (text) return text;
  }
  return card.title ? `Tell me more about this: ${card.title}` : 'Tell me more about this insight.';
}

// ---------------------------------------------------------------------------
// Card component
// ---------------------------------------------------------------------------

interface NotifCardProps {
  card: ProactiveCard;
  onTap: (card: ProactiveCard) => void;
  onDismiss: (card: ProactiveCard) => void;
}

function NotifCard({ card, onTap, onDismiss }: NotifCardProps) {
  const color = laneColor(card.lane);
  const impact = fmtRupees(card.impact_rupees);

  return (
    <TouchableOpacity style={s.card} activeOpacity={0.85} onPress={() => onTap(card)}>
      <View style={s.cardHeader}>
        <View style={[s.lanePill, { backgroundColor: color + '18' }]}>
          <Text style={[s.laneText, { color }]}>{laneLabel(card.lane).toUpperCase()}</Text>
        </View>
        {impact && (
          <View style={s.impactBadge}>
            <Text style={s.impactText}>{impact}</Text>
          </View>
        )}
        <TouchableOpacity
          style={s.dismissBtn}
          hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
          onPress={() => onDismiss(card)}
        >
          <MaterialCommunityIcons name="close" size={15} color={Colors.textLight} />
        </TouchableOpacity>
      </View>

      <View style={s.cardBody}>
        <Text style={s.cardIcon}>{card.icon || '🔎'}</Text>
        <View style={s.cardText}>
          <Text style={s.cardTitle} numberOfLines={2}>{card.title}</Text>
          {!!card.body && <Text style={s.cardDesc} numberOfLines={3}>{card.body}</Text>}
        </View>
      </View>

      <View style={s.cardFooter}>
        <View style={s.askChip}>
          <MaterialCommunityIcons name="chat-outline" size={13} color={Colors.primary} />
          <Text style={s.askChipText}>Ask DUX IQ</Text>
        </View>
        <MaterialCommunityIcons name="chevron-right" size={16} color={Colors.textLight} />
      </View>
    </TouchableOpacity>
  );
}

// ---------------------------------------------------------------------------
// Screen
// ---------------------------------------------------------------------------

export default function NotificationsScreen() {
  const { merchantId } = useMerchant();
  const [cards, setCards] = useState<ProactiveCard[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [chatVisible, setChatVisible] = useState(false);
  const [activeCard, setActiveCard] = useState<ProactiveCard | null>(null);
  const [refreshingIntelligence, setRefreshingIntelligence] = useState(false);

  const load = useCallback(async (isRefresh = false) => {
    if (!merchantId) return;
    if (isRefresh) setRefreshing(true); else setLoading(true);
    setError(null);
    try {
      const data = await api.getProactiveCards(merchantId, 'all');
      setCards(data.cards ?? []);
    } catch (e: any) {
      setError(e?.message ?? 'Failed to load notifications.');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [merchantId]);

  useEffect(() => { load(); }, [load]);

  const handleTap = useCallback((card: ProactiveCard) => {
    setActiveCard(card);
    setChatVisible(true);
    api.acknowledgeProactiveCard(merchantId, card.dedupe_key).catch(() => {});
  }, [merchantId]);

  const handleRefreshIntelligence = useCallback(async () => {
    if (!merchantId || refreshingIntelligence) return;
    setRefreshingIntelligence(true);
    try {
      await api.refreshProactiveCards(merchantId);
      await load();
    } catch {
      // silent — load() will show error if needed
    } finally {
      setRefreshingIntelligence(false);
    }
  }, [merchantId, refreshingIntelligence, load]);

  const handleDismiss = useCallback(async (card: ProactiveCard) => {
    setCards(prev => prev.filter(c => c.dedupe_key !== card.dedupe_key));
    try {
      await api.dismissProactiveCard(merchantId, card.dedupe_key);
    } catch {
      // silent — already removed from UI
    }
  }, [merchantId]);

  return (
    <SafeAreaView style={s.safeArea} edges={['top', 'left', 'right']}>
      {/* Header */}
      <View style={s.header}>
        <MaterialCommunityIcons name="bell-outline" size={22} color={Colors.primary} style={{ marginRight: 8 }} />
        <Text style={s.headerTitle}>Insights</Text>
        {cards.length > 0 && (
          <View style={s.countBadge}>
            <Text style={s.countBadgeText}>{cards.length}</Text>
          </View>
        )}
        <TouchableOpacity
          style={s.refreshBtn}
          onPress={handleRefreshIntelligence}
          disabled={refreshingIntelligence}
          hitSlop={{ top: 8, bottom: 8, left: 8, right: 8 }}
        >
          {refreshingIntelligence
            ? <ActivityIndicator size="small" color={Colors.primary} />
            : <MaterialCommunityIcons name="refresh" size={20} color={Colors.primary} />}
        </TouchableOpacity>
      </View>

      {loading && !refreshing ? (
        <View style={s.center}>
          <ActivityIndicator color={Colors.primary} size="large" />
          <Text style={s.centerText}>Loading insights…</Text>
        </View>
      ) : error ? (
        <View style={s.center}>
          <MaterialCommunityIcons name="wifi-off" size={40} color={Colors.textLight} />
          <Text style={s.centerText}>{error}</Text>
          <TouchableOpacity style={s.retryBtn} onPress={() => load()}>
            <Text style={s.retryText}>Retry</Text>
          </TouchableOpacity>
        </View>
      ) : (
        <ScrollView
          contentContainerStyle={s.scroll}
          refreshControl={
            <RefreshControl
              refreshing={refreshing}
              onRefresh={() => load(true)}
              tintColor={Colors.primary}
            />
          }
        >
          {cards.length === 0 ? (
            <View style={s.empty}>
              <MaterialCommunityIcons name="bell-check-outline" size={48} color={Colors.textLight} />
              <Text style={s.emptyTitle}>All caught up</Text>
              <Text style={s.emptySubtitle}>No new insights right now. Pull down to check again.</Text>
            </View>
          ) : (
            cards.map(card => (
              <NotifCard
                key={card.dedupe_key}
                card={card}
                onTap={handleTap}
                onDismiss={handleDismiss}
              />
            ))
          )}
          <View style={{ height: 32 }} />
        </ScrollView>
      )}

      <DuxIQChat
        visible={chatVisible}
        onClose={() => { setChatVisible(false); setActiveCard(null); }}
        merchantId={merchantId}
        initialPrompt={activeCard ? cardInitialPrompt(activeCard) : undefined}
        onFirstMessage={activeCard ? () => {
          api.convertProactiveCard(merchantId, activeCard.dedupe_key).catch(() => {});
        } : undefined}
      />
    </SafeAreaView>
  );
}

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const s = StyleSheet.create({
  safeArea: { flex: 1, backgroundColor: Colors.background },

  header: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingHorizontal: 20,
    paddingVertical: 16,
    borderBottomWidth: 1,
    borderBottomColor: Colors.border,
    backgroundColor: Colors.white,
  },
  headerTitle: {
    fontSize: 18,
    fontWeight: '700',
    color: Colors.textMain,
    flex: 1,
  },
  countBadge: {
    backgroundColor: Colors.primary,
    borderRadius: 10,
    minWidth: 20,
    height: 20,
    alignItems: 'center',
    justifyContent: 'center',
    paddingHorizontal: 5,
  },
  countBadgeText: { color: Colors.white, fontSize: 11, fontWeight: '700' },
  refreshBtn: {
    marginLeft: 10,
    width: 32,
    height: 32,
    alignItems: 'center',
    justifyContent: 'center',
  },

  center: { flex: 1, alignItems: 'center', justifyContent: 'center', gap: 12, padding: 32 },
  centerText: { color: Colors.textMuted, fontSize: 14, textAlign: 'center' },
  retryBtn: {
    marginTop: 4,
    paddingHorizontal: 20,
    paddingVertical: 8,
    borderRadius: 8,
    backgroundColor: Colors.primaryLight,
  },
  retryText: { color: Colors.primary, fontWeight: '700', fontSize: 13 },

  scroll: { padding: 16, gap: 12 },

  empty: { alignItems: 'center', justifyContent: 'center', paddingTop: 80, gap: 10 },
  emptyTitle: { fontSize: 16, fontWeight: '700', color: Colors.textMain },
  emptySubtitle: { fontSize: 13, color: Colors.textMuted, textAlign: 'center', paddingHorizontal: 24 },

  card: {
    backgroundColor: Colors.white,
    borderRadius: 14,
    padding: 16,
    borderWidth: 1,
    borderColor: Colors.border,
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.05,
    shadowRadius: 4,
    elevation: 2,
  },
  cardHeader: {
    flexDirection: 'row',
    alignItems: 'center',
    marginBottom: 10,
    gap: 6,
  },
  lanePill: {
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 6,
  },
  laneText: { fontSize: 10, fontWeight: '800', letterSpacing: 0.5 },
  impactBadge: {
    backgroundColor: Colors.successLight,
    paddingHorizontal: 7,
    paddingVertical: 3,
    borderRadius: 6,
  },
  impactText: { color: Colors.success, fontSize: 11, fontWeight: '700' },
  dismissBtn: { marginLeft: 'auto' },

  cardBody: { flexDirection: 'row', gap: 10, marginBottom: 12 },
  cardIcon: { fontSize: 26, lineHeight: 32 },
  cardText: { flex: 1 },
  cardTitle: { fontSize: 14, fontWeight: '700', color: Colors.textMain, lineHeight: 20, marginBottom: 3 },
  cardDesc: { fontSize: 13, color: Colors.textMuted, lineHeight: 18 },

  cardFooter: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: Colors.border,
  },
  askChip: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 4,
  },
  askChipText: { fontSize: 12, fontWeight: '600', color: Colors.primary },
});
