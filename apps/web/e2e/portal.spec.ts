import { expect, type Page, test } from "@playwright/test";
import { rest, token } from "./env";

async function signInAs(page: Page, who: "Alex" | "Sam" | "Kim") {
  await page.goto("/");
  await page.getByRole("button", { name: new RegExp(who) }).click();
}

test("signed out: only the Google button and the disclaimer", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("button", { name: "Continue with Google" })).toBeVisible();
  await expect(page.getByText("not a medical device")).toBeVisible();
  await expect(page.getByText("Possible seizure-like movement")).toHaveCount(0);
});

test("someone on no household's list sees the not-on-the-list page", async ({ page }) => {
  await signInAs(page, "Kim");
  await expect(page.getByRole("heading", { name: /isn’t on the list/ })).toBeVisible();
  await expect(page.getByText("kim@example.com")).toBeVisible();
});

test("admin sees the open alert, the clip and the admin-only tools", async ({ page }) => {
  await signInAs(page, "Alex");
  await expect(page.getByText("Nobody is checking yet").first()).toBeVisible();
  await page.getByRole("link", { name: "Watch clip" }).click();
  await expect(page.getByText("Texted Alex and Sam")).toBeVisible();
  await expect(page.getByRole("switch", { name: /Keep past/ })).toBeVisible();
  await expect(page.getByRole("button", { name: "Download" })).toBeVisible();
  await page.getByRole("button", { name: /^Watch/ }).click();
  await expect(page.locator("video")).toBeVisible();
  await expect.poll(() => page.locator("video").evaluate((v: HTMLVideoElement) => v.readyState))
    .toBeGreaterThan(0);
});

test("false alarm asks once more before stopping reminders", async ({ page }) => {
  await signInAs(page, "Alex");
  await page.getByRole("button", { name: "False alarm", exact: true }).click();
  await expect(page.getByRole("button", { name: "Yes, false alarm" })).toBeVisible();
  await page.getByRole("button", { name: "Cancel" }).click();
  await expect(page.getByText("Nobody is checking yet").first()).toBeVisible();
});

test("family member can act and add notes but gets no admin tools", async ({ page }) => {
  await signInAs(page, "Sam");
  await page.getByRole("link", { name: "Watch clip" }).click();
  await expect(page.getByText("Texted everyone on the list")).toBeVisible();
  await expect(page.getByRole("switch", { name: /Keep past/ })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Download" })).toHaveCount(0);
  await page.getByRole("button", { name: "I’m checking" }).click();
  await expect(page.getByRole("heading", { name: "Checking" })).toBeVisible();
  await page.getByLabel("Add a note").fill("On my way to look.");
  await page.getByRole("button", { name: "Save note" }).click();
  await expect(page.getByText("On my way to look.")).toBeVisible();
});

test("a handled alert's status can be changed", async ({ page }) => {
  await signInAs(page, "Alex");
  await page.locator("a.row").first().click();
  await page.getByRole("button", { name: "Change status" }).click();
  await page.getByRole("group", { name: "Change status" }).getByRole("button", { name: "Needs review" }).click();
  await expect(page.getByRole("heading", { name: "Needs review" })).toBeVisible();
  await expect(page.getByText("marked it for review")).toBeVisible();
});

test.describe("server-side enforcement (not just hidden buttons)", () => {
  test("signed-out callers read nothing", async () => {
    const r = await rest("/rest/v1/incidents?select=id", null);
    expect(r.ok).toBe(false); // the anon role has no grant at all
    expect((await r.json()).code).toBe("42501");
  });

  test("an outsider reads nothing", async () => {
    const kim = await token("kim@example.com");
    expect(await (await rest("/rest/v1/incidents?select=id", kim)).json()).toEqual([]);
    expect(await (await rest("/rest/v1/clips?select=id", kim)).json()).toEqual([]);
  });

  test("family: no text-message records, no download links, cannot keep clips", async () => {
    const sam = await token("sam@example.com");
    expect(await (await rest("/rest/v1/notifications?select=id", sam)).json()).toEqual([]);
    const clips = await (await rest("/rest/v1/clips?select=id", sam)).json() as { id: string }[];
    expect(clips.length).toBeGreaterThan(0);
    const clip = clips[0]!.id;
    const view = await rest("/functions/v1/clip-url", sam, {
      method: "POST",
      body: JSON.stringify({ clip_id: clip }),
    });
    expect(view.status).toBe(200);
    const dl = await rest("/functions/v1/clip-url", sam, {
      method: "POST",
      body: JSON.stringify({ clip_id: clip, download: true }),
    });
    expect(dl.status).toBe(403);
    const keep = await rest("/rest/v1/rpc/set_clip_preserved", sam, {
      method: "POST",
      body: JSON.stringify({ p_clip: clip, p_preserved: true }),
    });
    expect(keep.ok).toBe(false);
  });

  test("admin may download", async () => {
    const alex = await token("alex@example.com");
    const clips = await (await rest("/rest/v1/clips?select=id", alex)).json() as { id: string }[];
    const dl = await rest("/functions/v1/clip-url", alex, {
      method: "POST",
      body: JSON.stringify({ clip_id: clips[0]!.id, download: true }),
    });
    expect(dl.status).toBe(200);
  });
});
