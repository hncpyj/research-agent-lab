import { test, expect } from '@playwright/test';

const app = 'http://127.0.0.1:8765';
const password = 'Fixture!Password123';

test('production public site renders without browser errors', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto('http://127.0.0.1:4173');
  await expect(page.locator('#root')).not.toBeEmpty();
  await expect(page.locator('h1')).toBeVisible();
  expect(errors).toEqual([]);
});

test('sign in, refresh, inspect billing, sign out', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(app + '/login');
  await page.locator('input[name="email"]').fill('owner@example.test');
  await page.locator('input[name="password"]').fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.locator('#app')).toBeVisible();
  await page.reload();
  await expect(page.locator('#app')).toBeVisible();
  await page.locator('#profile-button').click();
  await page.locator('#profile-menu').getByRole('button', { name: 'Billing', exact: true }).click();
  await expect(page.locator('#account-page-billing')).toBeVisible();
  const billing = await page.request.get(app + '/api/account/billing');
  expect((await billing.json()).subscription.status).toBe('none');
  const created = await page.request.post(app + '/api/sessions', { data: { topic: 'QA ownership boundary', autostart: false } });
  expect(created.status()).toBe(201);
  const sessionId = (await created.json()).session_id;
  await page.request.post(app + '/api/auth/logout');
  await page.reload();
  await expect(page.getByRole('heading', { name: 'Sign in to your account' })).toBeVisible();
  expect((await page.request.get(app + '/api/sessions')).status()).toBe(401);
  expect((await page.request.get(app + '/api/sessions/' + sessionId)).status()).toBe(401);
  expect(errors).toEqual([]);
});

test('wrong password is refused in the browser', async ({ page }) => {
  await page.goto(app + '/login');
  await page.locator('input[name="email"]').fill('owner@example.test');
  await page.locator('input[name="password"]').fill('Wrong!Password123');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('alert')).not.toBeEmpty();
  await expect(page.getByRole('heading', { name: 'Sign in to your account' })).toBeVisible();
});

test('signup, verification, token replay and cross-user isolation', async ({ page, request }) => {
  expect((await request.post(app + '/api/auth/login', { data: { email: 'owner@example.test', password } })).ok()).toBe(true);
  await page.goto(app + '/signup');
  await page.locator('input[name="email"]').fill('member@example.test');
  await page.locator('input[name="password"]').fill(password);
  await page.locator('input[name="confirm"]').fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();
  await expect.poll(async () => (await (await request.get(app + '/__qa/outbox')).json()).length).toBeGreaterThan(0);
  const outbox = await (await request.get(app + '/__qa/outbox')).json();
  const token = outbox.find((message: { email: string }) => message.email === 'member@example.test').token;
  await page.goto(app + '/verify-email#token=' + encodeURIComponent(token));
  await page.getByRole('button', { name: 'Verify email' }).click();
  await expect(page.locator('#app')).toBeVisible();
  expect((await (await page.request.get(app + '/api/auth/me')).json()).user.email).toBe('member@example.test');
  const created = await request.post(app + '/api/sessions', { data: { topic: 'Private owner research', autostart: false } });
  expect(created.status()).toBe(201);
  const sessionId = (await created.json()).session_id;
  expect((await page.request.get(app + '/api/sessions/' + sessionId)).status()).toBe(404);
  expect((await page.request.delete(app + '/api/sessions/' + sessionId)).status()).toBe(404);
  expect((await request.get(app + '/api/sessions/' + sessionId)).status()).toBe(200);
  const replay = await page.request.post(app + '/api/auth/verify', { data: { token } });
  expect(replay.ok()).toBe(false);
});
