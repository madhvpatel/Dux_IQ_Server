import path from 'node:path';

import { expect, test } from '@playwright/test';

import {
  loginAsSeededMerchant,
  mockChatApis,
  mockMerchantOptions,
  mockSurfaceApis,
} from './test-helpers';

test.describe('UI Resilience', () => {
  test('dashboard shows retry state when snapshot call fails', async ({ page }) => {
    await mockMerchantOptions(page);
    await page.route('**/api/v1/merchant/snapshot**', route =>
      route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'boom' }) }),
    );

    await loginAsSeededMerchant(page, { waitForDashboard: false });
    await expect(page.getByText('API 500: {"detail":"boom"}')).toBeVisible();
    await expect(page.getByText('Retry')).toBeVisible();
  });

  test('chat renders clarifying answers and follow-up chips from mocked ask responses', async ({ page }) => {
    await mockSurfaceApis(page);
    await mockChatApis(page);
    await page.route('**/api/v1/ask', async route => {
      const request = route.request();
      const body = JSON.parse(request.postData() || '{}');
      if (String(body.prompt || '').includes('ambiguous')) {
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({
            answer: 'Do you want the last 7 days or last 30 days?',
            follow_ups: ['Last 7 days', 'Last 30 days'],
            sources: [],
            agent_name: 'orchestrator',
            trace: {
              turn_id: 'turn_mock',
              selected_route: 'analysis',
              selected_agent: 'orchestrator',
              handoff_chain: ['orchestrator'],
              tool_calls: [],
              tool_results: [],
              validation_status: 'clean',
              verification_status: 'Not applicable',
              final_state: 'clarify',
              latency_ms: 120,
            },
          }),
        });
        return;
      }
      await route.fallback();
    });

    await loginAsSeededMerchant(page);
    await page.getByTestId('btn-ask-dux-iq').click();
    await page.getByTestId('dux-iq-chat-input').fill('ambiguous prompt');
    await page.getByTestId('dux-iq-chat-send').click();
    await expect(page.getByText('Do you want the last 7 days or last 30 days?')).toBeVisible();
    await expect(page.getByTestId('dux-iq-followup-0')).toBeVisible();
    await expect(page.getByTestId('dux-iq-followup-1')).toBeVisible();
  });

  test('dispute evidence upload shows success with mocked backend response', async ({ page }) => {
    await mockSurfaceApis(page);
    await page.route('**/api/v1/dispute/upload-receipt', route =>
      route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          ok: true,
          error: null,
          evidence_id: 'evidence:test:1',
          confidence: 'high',
          extracted: {
            amount: '1200',
            date: '2026-04-18',
            transaction_id: 'TXN-123',
          },
        }),
      }),
    );

    await loginAsSeededMerchant(page);
    await page.getByTestId('nav-disputes').click();
    const uploadButton = page.locator('[data-testid^="chargeback-upload-"]').first();
    await expect(uploadButton).toBeVisible({ timeout: 20_000 });
    await uploadButton.click();
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      page.getByTestId('evidence-sheet-choose-gallery').click(),
    ]);
    await chooser.setFiles(path.resolve(__dirname, '../assets/images/icon.png'));
    await expect(page.getByText('Evidence Submitted')).toBeVisible();
    await expect(page.getByText('TXN-123')).toBeVisible();
  });

  test('dispute evidence upload shows error when backend fails', async ({ page }) => {
    await mockSurfaceApis(page);
    await page.route('**/api/v1/dispute/upload-receipt', route =>
      route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'upload failed' }),
      }),
    );

    await loginAsSeededMerchant(page);
    await page.getByTestId('nav-disputes').click();
    const uploadButton = page.locator('[data-testid^="chargeback-upload-"]').first();
    await expect(uploadButton).toBeVisible({ timeout: 20_000 });
    await uploadButton.click();
    const [chooser] = await Promise.all([
      page.waitForEvent('filechooser'),
      page.getByTestId('evidence-sheet-choose-gallery').click(),
    ]);
    await chooser.setFiles(path.resolve(__dirname, '../assets/images/icon.png'));
    await expect(page.getByText('API 500: {"detail":"upload failed"}')).toBeVisible({ timeout: 20_000 });
  });
});
