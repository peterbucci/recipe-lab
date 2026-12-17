interface DemoSandboxInformationProps {
  contactUrl: string;
  expiresAt: string;
  sessionEndsAt?: string | null;
  variant: "entry" | "details";
}

const UTC_DATE_FORMATTER = new Intl.DateTimeFormat("en-US", {
  day: "numeric",
  month: "short",
  timeZone: "UTC",
  weekday: "short",
});

const UTC_TIME_FORMATTER = new Intl.DateTimeFormat("en-US", {
  hour: "numeric",
  hour12: true,
  minute: "2-digit",
  second: "2-digit",
  timeZone: "UTC",
});

export function formatDemoExpiry(expiresAt: string) {
  const expiry = new Date(expiresAt);
  return `${UTC_DATE_FORMATTER.format(expiry)} at ${UTC_TIME_FORMATTER.format(expiry)} GMT`;
}

export function DemoSandboxInformation({
  contactUrl,
  expiresAt,
  sessionEndsAt,
  variant,
}: DemoSandboxInformationProps) {
  const contactEmail = contactUrl.startsWith("mailto:")
    ? contactUrl.slice(7)
    : null;
  const reset = (
    <p>
      Everyone shares a reset time. Each demo lasts at most 24 hours and may
      reset early. By <time dateTime={expiresAt}>{formatDemoExpiry(expiresAt)}</time>,
      the reset removes demo accounts, drafts, published recipes and activity.
    </p>
  );

  if (variant === "entry") {
    return (
      <div className="demo-sandbox-information">
        <p>
          Start with a temporary demo account—no email or real name required.
          You can publish recipes, make your own versions, save and rate
          recipes, and follow other cooks.
        </p>
        <p>
          Anything you publish is public, so please don’t include personal or
          sensitive information. Demo activity isn’t used for advertising,
          profiling, or ML training.
        </p>
        {reset}
        <p>
          Signing out ends access immediately. Public recipes may remain visible
          until the reset. Starting again gives you a
          new account with none of your previous work.
        </p>
        <p>
          Questions about demo data?{" "}
          <strong>
            <a href={contactUrl} rel="noreferrer">
              Contact {contactEmail ?? "the operator"}
            </a>
          </strong>
          .
        </p>
      </div>
    );
  }

  return (
    <div className="demo-sandbox-information">
      <p>
        You’re using a temporary Recipe Lab account created just for this demo.
        No email or real name is attached to it.
      </p>
      <p>
        Recipes and profiles you publish are visible to anyone using the demo,
        so please don’t include personal or sensitive information. Demo
        activity isn’t used for advertising, profiling, or ML training.
      </p>
      {reset}
      <p>
        {sessionEndsAt && Date.parse(sessionEndsAt) < Date.parse(expiresAt) ? (
          <>Your visit ends by <time dateTime={sessionEndsAt}>{formatDemoExpiry(sessionEndsAt)}</time>.{" "}</>
        ) : null}
        Signing out ends access immediately. You can’t return to this account.
        Public recipes may remain visible until the reset.
      </p>
      <p>
        Questions about your demo data?{" "}
        <strong>
          <a href={contactUrl} rel="noreferrer">
            Contact {contactEmail ?? "the operator"}
          </a>
        </strong>
        .
      </p>
    </div>
  );
}
