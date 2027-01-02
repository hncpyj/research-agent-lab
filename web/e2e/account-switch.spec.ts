import { test, expect, type Page } from '@playwright/test';

const app = 'http://127.0.0.1:8765';
const google = 'google@example.test';
const owner = 'owner@example.test';

async function checkAccount(page: Page, email: string) {
  await expect(page.locator('#profile-menu-email')).toHaveText(email);
  const me = await page.request.get(app + '/api/auth/me');
  expect((await me.json()).user.email).toBe(email);
}

test.beforeEach(async ({ page }) => {
  const login = await page.request.post(app + "/api/auth/login", { data: { email: owner, password: "Fixture!Password123" } });
  expect(login.ok()).toBe(true);
  const session = await page.request.post(app + '/__qa/google-session');
  expect((await session.json()).email).toBe(google);
});

test('login page resumes an existing Google session', async ({ page }) => {
  await page.goto(app + '/login');
  await expect(page).toHaveURL(app + '/app');
  await checkAccount(page, google);
});

for (const email of ['absent@example.test', owner]) {
  test('password login with an existing Google cookie: ' + email, async ({ page }) => {
    const result = await page.request.post(app + '/api/auth/login', {
      data: { email, password: 'Fixture!Password123' },
    });
    expect(result.status()).toBe(email === owner ? 200 : 401);
    await page.goto(app + '/app');
    await checkAccount(page, email === owner ? owner : google);
  });
}

test('sign out of Google and sign in with the password form', async ({ page }) => {
  expect((await page.request.post(app + '/api/auth/logout')).ok()).toBe(true);
  await page.goto(app + '/login');
  await page.locator('input[name="email"]').fill(owner);
  await page.locator('input[name="password"]').fill('Fixture!Password123');
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await checkAccount(page, owner);
  await page.reload();
  await checkAccount(page, owner);
});
