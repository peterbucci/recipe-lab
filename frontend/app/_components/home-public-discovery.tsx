import Link from "next/link";

import {
  fetchFeaturedRecipes,
  fetchRecipeCategories,
} from "../../features/recipes/browse/recipe-browse-server-api";
import type { RecipeCategoryList } from "../../features/recipes/shared/recipe-contracts";
import { HomePublicFailureReporter } from "./home-load-state";
import { HomeRecipeShelf } from "./home-recipe-shelf";

function publicResult<T>(result: PromiseSettledResult<T>): T | null {
  return result.status === "fulfilled" ? result.value : null;
}

function RecipeCategories({ data }: { data: RecipeCategoryList | null }) {
  return (
    <section
      className="home-content-section home-recipe-categories"
      aria-labelledby="home-categories-heading"
    >
      <header className="home-content-section__heading home-content-section__heading--compact">
        <div>
          <h2
            className="home-content-section__title"
            id="home-categories-heading"
          >
            Explore by category
          </h2>
        </div>
      </header>

      {data === null ? (
        <div
          aria-label="Recipe categories unavailable"
          className="home-section-state home-section-state--unavailable"
        >
          <p>Unavailable</p>
        </div>
      ) : data.items.length === 0 ? (
        <div className="home-section-state">
          <p>There are no active categories yet.</p>
          <Link href="/recipes">Explore every recipe</Link>
        </div>
      ) : (
        <nav className="home-category-links" aria-label="Recipe categories">
          {data.items.map((category) => (
            <Link
              key={category.id}
              className="home-category-link"
              href={`/recipes?category=${encodeURIComponent(category.slug)}`}
            >
              {category.name}
            </Link>
          ))}
        </nav>
      )}
    </section>
  );
}

export async function HomePublicDiscovery({
  recommendationsEnabled = false,
}: { recommendationsEnabled?: boolean } = {}) {
  const [featuredResult, categoriesResult] = await Promise.allSettled([
    fetchFeaturedRecipes(),
    fetchRecipeCategories(),
  ]);
  const failed = [featuredResult, categoriesResult].some(
    (result) => result.status === "rejected",
  );

  return (
    <div className="home-public-discovery">
      <HomePublicFailureReporter failed={failed} />
      <HomeRecipeShelf
        enabled={recommendationsEnabled}
        featured={publicResult(featuredResult)}
      />
      <RecipeCategories data={publicResult(categoriesResult)} />
    </div>
  );
}
