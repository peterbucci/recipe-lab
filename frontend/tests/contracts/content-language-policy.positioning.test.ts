import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { REPOSITORY_ROOT } from "./content-language-policy-scanner";

const HOME_SOURCES = [
  "frontend/app/page.tsx",
  "frontend/app/_components/home-public-discovery.tsx",
  "frontend/app/_components/home-recipe-shelf.tsx",
  "frontend/app/_components/home-recipe-shelf-card.tsx",
];

function read(path: string) {
  return readFileSync(resolve(REPOSITORY_ROOT, path), "utf8").replace(/\r\n/g, "\n");
}

describe("public product language policy", () => {
  it("keeps public positioning limited to the shipped cook experience", () => {
    const readme = read("README.md");
    const frontendGuidance = read("docs/frontend.md");

    expect(readme).toMatch(
      /version-controlled cooking platform[\s\S]{0,320}keeps each published version[\s\S]{0,220}compare what changed/,
    );
    expect(readme).toContain("[Recommendations](docs/recommendations.md)");
    expect(readme).toContain("[Frontend](docs/frontend.md)");
    expect(frontendGuidance).toContain("## Product language");

    const publicReadme = readme.split("## Recommendation experiments", 1)[0];
    const positioningSources = [
      ...HOME_SOURCES,
      "frontend/app/layout.tsx",
      "frontend/app/onboarding/page.tsx",
      "frontend/app/sign-in/page.tsx",
      "frontend/features/account/onboarding-form.tsx",
    ].map(read);
    positioningSources.unshift(publicReadme);
    const unsupportedClaims =
      /remember(?:s|ed)? what worked|learned substitutions?|personal intelligence|outcome[- ]based recommendations?|picked for you|tailored to your cooking|get recommendations shaped by your activity|AI[- ]powered|learns? from your cooking/i;

    for (const source of positioningSources)
      expect(source).not.toMatch(unsupportedClaims);
  });

  it("separates the local rankers from public release and offline models", () => {
    const readme = read("README.md");
    const guidance = read("docs/recommendations.md");
    expect(readme).toContain("local experiment with synthetic accounts");
    expect(readme).toContain("off by default and unavailable in the portfolio demo and production");
    expect(guidance).toContain("**Featured** is the default");
    expect(guidance).toContain("only in a local experiment with synthetic accounts");
    expect(guidance).toContain("off by default and unavailable in the public sandbox and production");
    expect(guidance).toContain("defaults to `baseline-v1`");
    expect(guidance).toContain("local member experiment can also run `content-v2`");
    expect(guidance).toContain("The research preview stays on the baseline");
    expect(guidance).toContain("FastAPI never imports the offline package or trains a model");
  });

  it("uses the preferred relationship and similarity labels", () => {
    const home = HOME_SOURCES.map(read).join("\n");
    const detail = [
      read("frontend/features/recipes/detail/recipe-detail-view.tsx"),
      read("frontend/features/recipes/shared/recipe-family-navigator.tsx"),
    ].join("\n");
    const similarity = read(
      "frontend/features/recipes/authoring/duplicate/recipe-duplicate-preflight-review.tsx",
    );

    expect(home).toContain("Featured recipes");
    expect(home).toContain("For you");
    expect(home).toContain("Why this recipe?");
    expect(detail).toContain("Based on");
    expect(detail).toContain("Recipe history");
    expect(similarity).toMatch(/your version/i);
    expect(similarity).toMatch(/similar recipes/i);
  });
});
