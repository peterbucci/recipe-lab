import { readFile } from "node:fs/promises";
import { join } from "node:path";

// Pre-render a standalone document without the app shell or its session lookup.
export const dynamic = "force-static";

export async function GET() {
  const walkthrough = await readFile(
    join(process.cwd(), "app", "recommenders", "walkthrough.html"),
    "utf8",
  );
  const html = walkthrough.replace(
    "<!-- recipe-navigation -->",
    '<a class="back" href="/recipes"><span aria-hidden="true">←</span> Back to recipes</a>',
  );
  return new Response(html, {
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Referrer-Policy": "no-referrer",
      "X-Content-Type-Options": "nosniff",
    },
  });
}
