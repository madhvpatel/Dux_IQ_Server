import { expect, test, type Page } from '@playwright/test';

import {
  loginAsSeededMerchant,
  mockChatApis,
  mockSurfaceApis,
  waitForThinkingToFinish,
} from './test-helpers';

async function expectChatHealthy(page: Page) {
  await expect(page.getByTestId('dux-iq-chat-modal')).toBeVisible();
  await expect(page.getByText('Something went wrong')).toHaveCount(0);
}

test.describe('Merchant Journeys', () => {
  test.beforeEach(async ({ page }) => {
    await mockSurfaceApis(page);
    await mockChatApis(page);
  });

  test('dashboard chat opens and completes a generic query', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('btn-ask-dux-iq').click();
    await expectChatHealthy(page);

    await page.getByTestId('dux-iq-chat-input').fill('Hi there');
    await page.getByTestId('dux-iq-chat-send').click();

    await waitForThinkingToFinish(page);
    await expect(page.getByTestId('dux-iq-resolve-yes')).toBeVisible();
    await page.getByTestId('dux-iq-resolve-yes').click();
    await page.getByTestId('star-rating-4').click();
    await expect(page.getByText('Chat has ended')).toBeVisible();
  });

  test('dashboard chat renders markdown answers as rich content', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('btn-ask-dux-iq').click();
    await expectChatHealthy(page);

    await page.getByTestId('dux-iq-chat-input').fill('formatting test');
    await page.getByTestId('dux-iq-chat-send').click();

    await waitForThinkingToFinish(page);
    await expect(page.getByText('Monthly Summary')).toBeVisible();
    await expect(page.getByText('down 18%')).toBeVisible();
    await expect(page.getByTestId('dux-iq-markdown-table')).toBeVisible();
    await expect(page.getByText('**down 18%**')).toHaveCount(0);
  });

  test('dashboard chat renders transaction tables as mobile cards', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('btn-ask-dux-iq').click();
    await expectChatHealthy(page);

    await page.getByTestId('dux-iq-chat-input').fill('transaction card test');
    await page.getByTestId('dux-iq-chat-send').click();

    await waitForThinkingToFinish(page);
    await expect(page.getByTestId('dux-iq-transaction-cards')).toBeVisible();
    await expect(page.getByTestId('dux-iq-transaction-card-0')).toBeVisible();
    await expect(page.getByText('453238763167')).toBeVisible();
    await expect(page.getByText('649.41')).toBeVisible();
  });

  test('dashboard chat upgrades ascii pipe tables into transaction cards', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('btn-ask-dux-iq').click();
    await expectChatHealthy(page);

    await page.getByTestId('dux-iq-chat-input').fill('ascii table test');
    await page.getByTestId('dux-iq-chat-send').click();

    await waitForThinkingToFinish(page);
    await expect(page.getByTestId('dux-iq-transaction-cards')).toBeVisible();
    await expect(page.getByText('TXN5EP006098')).toBeVisible();
    await expect(page.getByText('₹1,025.92')).toBeVisible();
  });

  test('settlement screen preserves contextual chat flow', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('nav-settlements').click();

    const settlement = page.locator('[data-testid^="settlement-item-"]').first();
    await expect(settlement).toBeVisible({ timeout: 20_000 });
    await settlement.click();

    await expectChatHealthy(page);
    await expect(page.getByTestId('dux-iq-followup-0')).toBeVisible();
    await page.getByTestId('dux-iq-followup-0').click();

    await waitForThinkingToFinish(page);
    await expect(page.getByTestId('dux-iq-chat-input')).toBeVisible();
    await page.getByTestId('dux-iq-chat-input').fill('How does this compare to last month?');
    await page.getByTestId('dux-iq-chat-send').click();
    await waitForThinkingToFinish(page);
    await expect(page.getByText('Something went wrong')).toHaveCount(0);
  });

  test('transactions screen seeds the general chat path', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('nav-transactions').click();

    const txn = page.locator('[data-testid^="transaction-item-"]').first();
    await expect(txn).toBeVisible({ timeout: 20_000 });
    await txn.click();

    await expectChatHealthy(page);
    await waitForThinkingToFinish(page);
    await expect(page.getByText('Something went wrong')).toHaveCount(0);
  });

  test('terminals screen seeds the terminal analysis chat path', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('nav-terminals').click();

    const terminal = page.locator('[data-testid^="terminal-item-"]').first();
    await expect(terminal).toBeVisible({ timeout: 20_000 });
    await terminal.click();

    await expectChatHealthy(page);
    await waitForThinkingToFinish(page);
    await expect(page.getByText('Something went wrong')).toHaveCount(0);
  });

  test('disputes screen opens both chat and evidence entry points', async ({ page }) => {
    await loginAsSeededMerchant(page);
    await page.getByTestId('nav-disputes').click();

    const askButton = page.locator('[data-testid^="chargeback-ask-"]').first();
    await expect(askButton).toBeVisible({ timeout: 20_000 });
    await askButton.click();
    await expectChatHealthy(page);
    await waitForThinkingToFinish(page);
    await page.getByTestId('dux-iq-close').click();

    const uploadButton = page.locator('[data-testid^="chargeback-upload-"]').first();
    await expect(uploadButton).toBeVisible();
    await uploadButton.click();
    await expect(page.getByTestId('evidence-sheet-close')).toBeVisible();
    await expect(page.getByTestId('evidence-sheet-choose-gallery')).toBeVisible();
    await page.getByTestId('evidence-sheet-close').click();
  });
});
