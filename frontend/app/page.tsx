import { Suspense } from "react";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";

import { HomeDashboardLayout } from "./_components/home-dashboard-layout";
import { HomePublicDiscovery } from "./_components/home-public-discovery";
import { SectionLoading } from "../shared/ui/loading-ui";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const cookieStore = await cookies();
  if (!cookieStore.get("recipe_lab_session")) {
    redirect("/recipes");
  }

  const recommendationsEnabled =
    process.env.MEMBER_RECOMMENDATIONS_ENABLED === "1" &&
    process.env.APP_ENVIRONMENT === "local" &&
    ["0", "false"].includes(process.env.SANDBOX_ENABLED ?? "false");

  return (
    <main id="main-content" className="home-dashboard">
      <HomeDashboardLayout>
        <Suspense
          fallback={
            <div className="home-public-discovery home-public-discovery--loading">
              <SectionLoading
                count={4}
                label="Loading recipe discovery…"
                layout="cards"
              />
            </div>
          }
        >
          <HomePublicDiscovery recommendationsEnabled={recommendationsEnabled} />
        </Suspense>
      </HomeDashboardLayout>
    </main>
  );
}
