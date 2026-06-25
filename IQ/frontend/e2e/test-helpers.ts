import { expect, type Page } from '@playwright/test';

export const TEST_MERCHANT_ID = process.env.DUXIQ_TEST_MERCHANT_ID || '100000000121215';

const merchantOptionsPayload = {
  default_merchant_id: TEST_MERCHANT_ID,
  merchants: [
    {
      merchant_id: TEST_MERCHANT_ID,
      label: 'Delhi Airport Parking | New Delhi',
      merchant_trade_name: 'Delhi Airport Parking',
      business_city: 'New Delhi',
      nature_of_business: 'Automobile Parking & Valet Services',
    },
  ],
};

const snapshotPayload = {
  snapshot: {
    merchant_profile: {
      merchant: {
        mid: TEST_MERCHANT_ID,
        merchant_trade_name: 'Delhi Airport Parking',
        business_city: 'New Delhi',
        nature_of_business: 'Automobile Parking & Valet Services',
      },
    },
    summary: {
      attempts: 1240,
      success_txns: 1172,
      fail_txns: 68,
      success_rate_pct: 94.5,
      success_gmv: 2489000,
      terminal_count: 4,
      open_chargebacks: 2,
    },
    cashflow: {
      amounts: {
        pending_amount: 48200,
        settled_amount: 911000,
      },
    },
    settlements: {
      rows: [
        {
          settlement_id: 261,
          amount_rupees: 24882,
          status: 'HELD',
          expected_date: '2026-04-17',
          settled_at: null,
        },
        {
          settlement_id: 262,
          amount_rupees: 31140,
          status: 'SETTLED',
          expected_date: '2026-04-15',
          settled_at: '2026-04-15',
        },
      ],
    },
  },
};

const transactionsPayload = {
  transactions: {
    rows: [
      {
        tx_id: 'TXN-1001',
        p_date: '2026-04-18',
        initiated_at: '2026-04-18T09:22:00Z',
        completed_at: '2026-04-18T09:22:05Z',
        payment_mode: 'UPI',
        status: 'FAILURE',
        response_code: 'U67',
        amount_rupees: 1250,
        terminal_id: 'TERM-11',
      },
      {
        tx_id: 'TXN-1002',
        p_date: '2026-04-18',
        initiated_at: '2026-04-18T10:01:00Z',
        completed_at: '2026-04-18T10:01:03Z',
        payment_mode: 'CARD',
        status: 'SUCCESS',
        response_code: '00',
        amount_rupees: 890,
        terminal_id: 'TERM-12',
      },
    ],
    error: null,
  },
};

const terminalsPayload = {
  terminals: {
    rows: [
      {
        terminal_id: 'TERM-11',
        attempts: 184,
        success_rate_pct: 72.4,
        success_gmv: 194000,
      },
      {
        terminal_id: 'TERM-12',
        attempts: 241,
        success_rate_pct: 96.1,
        success_gmv: 288000,
      },
    ],
    error: null,
  },
};

const disputesPayload = {
  chargebacks: {
    rows: [
      {
        chargeback_id: 'CB-401',
        status: 'OPEN',
        opened_at: '2026-04-12',
        due_by: '2026-04-22',
        amount_rupees: 2200,
        reason_code: '4837',
      },
    ],
  },
  summary: {
    chargebacks_count: 1,
    open_chargebacks_count: 1,
    overdue_chargebacks_count: 0,
    due_soon_chargebacks_count: 1,
    chargebacks_amount: 2200,
    top_reason: { reason_code: '4837', count: 1 },
    stage_distribution: [{ status: 'OPEN', count: 1 }],
  },
  refunds: {
    rows: [],
  },
};

function mockTrace(selectedAgent: string, selectedRoute = 'analysis', finalState = 'completed') {
  return {
    turn_id: `turn_${selectedAgent}`,
    selected_route: selectedRoute,
    selected_agent: selectedAgent,
    handoff_chain: [selectedAgent],
    tool_calls: [],
    tool_results: [],
    validation_status: 'clean',
    verification_status: 'Not applicable',
    final_state: finalState,
    latency_ms: 120,
  };
}

function mockChatResponse(answer: string, followUps: string[] = [], selectedAgent = 'orchestrator') {
  return {
    answer,
    follow_ups: followUps,
    sources: ['mock:playwright'],
    agent_name: selectedAgent,
    trace: mockTrace(selectedAgent),
  };
}

export async function mockMerchantOptions(page: Page) {
  await page.route('**/api/v1/merchants/options', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(merchantOptionsPayload),
    }),
  );
}

export async function mockSurfaceApis(page: Page) {
  await mockMerchantOptions(page);
  await page.route('**/api/v1/merchant/snapshot**', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(snapshotPayload),
    }),
  );
  await page.route('**/api/v1/merchant/transactions**', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(transactionsPayload),
    }),
  );
  await page.route('**/api/v1/merchant/terminal-performance**', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(terminalsPayload),
    }),
  );
  await page.route('**/api/v1/merchant/chargebacks**', route =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(disputesPayload),
    }),
  );
}

export async function mockChatApis(page: Page) {
  await page.route('**/api/v1/ask/settlement', async route => {
    const request = route.request();
    const body = JSON.parse(request.postData() || '{}');
    const prompt = String(body.prompt || '');
    const answer = prompt.includes('last month')
      ? 'This settlement is 8% lower than last month, mainly because MDR and GST deductions were higher.'
      : 'This settlement is held because the payout is still under review. I can break down deductions if you want.';
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(mockChatResponse(answer, ['Show the deduction breakdown'], 'settlement')),
    });
  });

  await page.route('**/api/v1/ask', async route => {
    const request = route.request();
    const body = JSON.parse(request.postData() || '{}');
    const prompt = String(body.prompt || '').toLowerCase();

    let answer = 'I found the relevant context and summarized the next step for you.';
    let followUps = ['Show the supporting details'];

    if (prompt.includes('hi')) {
      answer = 'Hi! I can help with settlements, transactions, terminals, disputes, and payouts.';
      followUps = ['Show my recent settlements'];
    } else if (prompt.includes('transaction card test')) {
      answer = [
        'Here are your last 2 transactions:',
        '',
        '| Date | Amount ₹ | Status | Channel | Card Type | Response Code | RRN | Settlement Status |',
        '| --- | ---: | --- | --- | --- | --- | --- | --- |',
        '| 2026-04-13 | 649.41 | SUCCESS | POS | DEBIT | 00 | 453238763167 | SETTLED |',
        '| 2026-04-08 | 1,111.86 | FAILED | POS | CREDIT | 51 | 931118590898 | FAILED |',
      ].join('\n');
      followUps = ['Analyze failed transactions'];
    } else if (prompt.includes('ascii table test')) {
      answer = [
        'Here are your last 2 transactions:',
        '',
        '| Date    | Amount | Status  | Channel | TXN ID       | RRN          |',
        '|---------|--------|---------|---------|--------------|--------------|',
        '| 2026-04-13 | ₹1,025.92 | SUCCESS | POS | TXN5EP006098 | 900084374902 |',
        '| 2026-04-06 | ₹100.00 | FAILED | POS | TXN13EP006098 | 786358972005 |',
      ].join('\n');
      followUps = ['Show more'];
    } else if (prompt.includes('formatting test')) {
      answer = [
        '## Monthly Summary',
        '',
        'Your GMV is **down 18%** versus the previous period.',
        '',
        '- Transaction count fell',
        '- Approval rate was stable',
        '',
        '1. Fix volume first',
        '2. Then review channel mix',
        '',
        '| Metric | This Month | Last Month |',
        '| --- | ---: | ---: |',
        '| GMV | **₹8,432** | ₹22,641 |',
      ].join('\n');
      followUps = ['Show the supporting details'];
    } else if (prompt.includes('transaction')) {
      answer = 'This transaction failed on UPI with response code U67, so you should check the issuer-side retry path first.';
      followUps = ['Show similar failed transactions'];
    } else if (prompt.includes('terminal')) {
      answer = 'This terminal is underperforming versus the rest of your fleet because its success rate is materially lower.';
      followUps = ['Compare it with other terminals'];
    } else if (prompt.includes('chargeback')) {
      answer = 'This chargeback is open and should be answered before the due date with receipt and authorization evidence.';
      followUps = ['Show the evidence checklist'];
    }

    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(mockChatResponse(answer, followUps)),
    });
  });
}

export async function loginAsSeededMerchant(page: Page, options?: { waitForDashboard?: boolean }) {
  await page.goto('/login');
  await expect(page.getByText('Select Merchant')).toBeVisible();
  const merchant = page.getByTestId(`merchant-option-${TEST_MERCHANT_ID}`);
  await expect(merchant).toBeVisible({ timeout: 20_000 });
  await merchant.click();

  if (options?.waitForDashboard === false) {
    return;
  }

  await expect(page.getByTestId('btn-ask-dux-iq')).toBeVisible({ timeout: 20_000 });
}

export async function waitForThinkingToFinish(page: Page, timeout = 30_000) {
  await expect(page.getByText('Thinking…')).toHaveCount(0, { timeout });
}
