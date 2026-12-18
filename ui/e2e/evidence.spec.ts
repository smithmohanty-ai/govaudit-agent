import { expect, test, type Page } from "@playwright/test";
import { readFileSync } from "node:fs";

// Serves the built web view with no API, so the page opens the recorded samples
// written by scripts/build_ui_samples.py from a real, seeded assessment.

const SHOTS = process.env.SHOTS; // folder for README screenshots, when set
const clean = JSON.parse(readFileSync("public/samples/fernhill.json", "utf8"));
const tampered = JSON.parse(
  readFileSync("public/samples/fernhill-tampered.json", "utf8"),
);

async function shot(page: Page, name: string) {
  if (!SHOTS) return;
  await page.waitForTimeout(700);
  await page.screenshot({ path: `${SHOTS}/${name}` });
}

test("graph renders every seeded run and the three controls", async ({
  page,
}) => {
  await page.goto("/?sample=clean");
  await expect(page.getByTestId("source")).toHaveText("Recorded sample");
  await expect(page.locator('[data-kind="run"]')).toHaveCount(
    clean.runs.length,
  );
  expect(clean.runs.length).toBe(25);
  await expect(page.locator('[data-kind="control"]')).toHaveCount(3);
  await expect(page.locator('[data-kind="system"]')).toHaveCount(1);
  await expect(page.getByTestId("verified")).toContainText(
    `Ledger verified: ${clean.integrity.checked} entries`,
  );
  await shot(page, "evidence-graph.png");
});

test("A3-03: one click on the unapproved payment shows no approval recorded", async ({
  page,
}) => {
  await page.goto("/?sample=clean");
  const f = clean.findings.find(
    (x: { reason: string }) => x.reason === "no approval for action",
  );
  await page.getByTestId(`gap-${f.seq}`).click();
  const chain = page.getByTestId("chain");
  await expect(chain).toContainText("no approval recorded for this run");
  await expect(
    page.getByTestId(`node-missing:${f.evidence.run_id}`),
  ).toBeVisible();
  await expect(
    page.getByTestId(`node-missing:${f.evidence.run_id}`),
  ).toContainText("no approval recorded");
  // Nodes off the chain are dimmed; the chain itself is lit.
  await expect(
    page.getByTestId(`node-run:${f.evidence.run_id}`),
  ).not.toHaveClass(/opacity-25/);
  await expect(page.getByTestId("node-control:GOV-01")).toHaveClass(
    /opacity-25/,
  );
  await shot(page, "evidence-chain-a3-03.png");
});

test("A3-04 to A3-06: gap report reasons are the ledger's reasons, word for word", async ({
  page,
}) => {
  await page.goto("/?sample=clean");
  await expect(page.getByTestId("control-HITL-01")).toContainText("FAIL");
  await expect(page.getByTestId("control-HITL-01")).toContainText("4 failing");
  await expect(page.getByTestId("control-GOV-01")).toContainText("PASS");
  for (const reason of [
    "action digest mismatch",
    "approval after action",
    "approval expired",
  ]) {
    const f = clean.findings.find(
      (x: { reason: string }) => x.reason === reason,
    );
    await expect(page.getByTestId(`gap-${f.seq}`)).toContainText(
      `HITL-01 FAIL: ${reason}`,
    );
  }
  const mismatch = clean.findings.find(
    (x: { reason: string }) => x.reason === "action digest mismatch",
  );
  await page.getByTestId(`gap-${mismatch.seq}`).click();
  await expect(page.getByTestId("chain")).toContainText(
    "does not match the action",
  );
});

test("clicking a passing tool span shows the approval that was used", async ({
  page,
}) => {
  await page.goto("/?sample=clean");
  const ok = clean.findings.find(
    (x: { status: string; evidence: { approval_used?: string } }) =>
      x.status === "PASS" && x.evidence.approval_used,
  );
  await page
    .getByTestId(`node-span:${ok.evidence.action_span.span_id}`)
    .click({ force: true });
  await expect(page.getByTestId("chain")).toContainText(
    ok.evidence.approval_used,
  );
  await expect(page.getByTestId("chain")).toContainText("matches the action");
});

test("A3-17: after a tampered entry the banner names the broken entry", async ({
  page,
}) => {
  await page.goto("/?sample=tampered");
  const n = tampered.integrity.first_bad_seq;
  expect(tampered.integrity.ok).toBe(false);
  const banner = page.getByTestId("tamper-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText(`Ledger integrity FAIL at entry ${n}`);
  await banner.getByRole("button", { name: `Show entry ${n}` }).click();
  await expect(page.getByTestId("chain")).toContainText(
    "does not match the hash it was written with",
  );
  await expect(page.getByTestId("chain")).toContainText(`#${n}`);
  await shot(page, "evidence-tamper.png");
});
