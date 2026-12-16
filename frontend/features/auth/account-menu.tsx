"use client";

import { usePathname, useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { AuthApiError, signOut } from "./auth-api";
import { useAuthSession } from "./auth-session-provider";
import { LoadingBlock } from "../../shared/ui/loading-ui";
import { GuardedLink, useNavigationBlocker } from "../../shared/navigation/navigation-blocker-provider";

interface SignOutActionProps {
  expectedUserId?: string;
  temporary?: boolean;
}

function SignOutAction({ expectedUserId, temporary }: SignOutActionProps) {
  const router = useRouter();
  const { replaceSession } = useAuthSession();
  const { confirmNavigation, setBlocked } = useNavigationBlocker();
  const mounted = useRef(false);
  const [signOutPending, setSignOutPending] = useState(false);
  const [signOutError, setSignOutError] = useState("");

  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  async function handleSignOut() {
    if (signOutPending || !confirmNavigation()) {
      return;
    }

    setSignOutPending(true);
    setSignOutError("");
    try {
      await signOut();
      if (!mounted.current) return;
      const cleared = replaceSession(
        temporary ? { status: "anonymous", demo_available: true } : { status: "anonymous" },
        expectedUserId,
      );
      if (!cleared) return;
      setBlocked(false);
      router.replace("/");
      router.refresh();
    } catch (reason) {
      if (!mounted.current) return;
      const expired = temporary
        ? "This demo ended. Start a new demo to continue."
        : "Your session expired. Sign in again to continue.";
      setSignOutError(
        reason instanceof AuthApiError && reason.status === 401
          ? expired
          : "We couldn’t sign you out. Please try again.",
      );
    } finally {
      if (mounted.current) setSignOutPending(false);
    }
  }

  return (
    <div className="account-menu__group account-menu__group--sign-out">
      <button
        className="account-menu__action"
        type="button"
        disabled={signOutPending}
        aria-busy={signOutPending}
        onClick={() => void handleSignOut()}
      >
        {signOutPending ? "Signing out…" : "Sign out"}
      </button>
      {signOutError ? (
        <p className="account-menu__error" role="alert">
          {signOutError}
        </p>
      ) : null}
    </div>
  );
}

export function AccountMenu() {
  const pathname = usePathname();
  const { sessionExpired, state, refreshSession } = useAuthSession();
  const menuRef = useRef<HTMLDetailsElement>(null);

  useEffect(() => {
    if (menuRef.current) {
      menuRef.current.open = false;
    }
  }, [pathname]);

  useEffect(() => {
    function closeMenuOnOutsidePointer(event: PointerEvent) {
      const menu = menuRef.current;
      if (!menu?.open || !(event.target instanceof Node) || menu.contains(event.target)) {
        return;
      }
      menu.open = false;
    }

    function closeMenuOnEscape(event: KeyboardEvent) {
      const menu = menuRef.current;
      if (event.key !== "Escape" || !menu?.open) {
        return;
      }
      event.preventDefault();
      menu.open = false;
      menu.querySelector("summary")?.focus();
    }

    document.addEventListener("pointerdown", closeMenuOnOutsidePointer, true);
    document.addEventListener("keydown", closeMenuOnEscape);
    return () => {
      document.removeEventListener("pointerdown", closeMenuOnOutsidePointer, true);
      document.removeEventListener("keydown", closeMenuOnEscape);
    };
  }, []);

  if (state.phase === "loading") {
    return (
      <div
        className="account-slot account-slot--loading"
        aria-busy="true"
      >
        <p
          className="visually-hidden"
          role={pathname === "/" ? undefined : "status"}
        >
          Checking account status…
        </p>
        <div className="account-slot__loading-content" aria-hidden="true">
          <LoadingBlock className="account-slot__loading-avatar" />
          <LoadingBlock className="account-slot__loading-name" />
          <LoadingBlock className="account-slot__loading-caret" />
        </div>
      </div>
    );
  }

  if (state.phase === "error") {
    return (
      <button
        className="nav-link account-retry"
        type="button"
        onClick={() => void refreshSession()}
      >
        Retry account
      </button>
    );
  }

  if (sessionExpired) {
    const returnTo = pathname || "/recipes";
    const temporary = state.session.status !== "anonymous" && state.session.temporary;
    return (
      <GuardedLink
        className="button button--primary account-sign-in"
        href={temporary ? "/sign-in" : `/sign-in?${new URLSearchParams({ return_to: returnTo }).toString()}`}
        target="_blank"
        rel="noopener noreferrer"
      >
        {temporary ? "Start a new demo" : "Sign in"}
      </GuardedLink>
    );
  }

  if (state.session.status === "anonymous") {
    return (
      <GuardedLink className="button button--primary account-sign-in" href="/sign-in">
        {state.session.demo_available ? "Try the demo" : "Sign in"}
      </GuardedLink>
    );
  }

  const { user } = state.session;
  const initial = user.display_name.trim().slice(0, 1).toLocaleUpperCase() || "C";
  const authenticated = state.session.status === "authenticated";
  const profileHref =
    state.session.status === "authenticated"
      ? `/cooks/${encodeURIComponent(state.session.user.handle)}`
      : null;
  const hasStaffTools =
    authenticated &&
    Boolean(
      state.session.capabilities?.review_ingredient_requests ||
        state.session.capabilities?.moderate_recipe_reports,
    );

  return (
    <details className="account-menu" ref={menuRef}>
      <summary aria-label={`Account menu for ${user.display_name}`}>
        <span className="account-menu__avatar" aria-hidden="true" data-initial={initial} />
        <span className="account-menu__name">{user.display_name}</span>
      </summary>
      <div className="account-menu__panel">
        {profileHref ? (
          <div className="account-menu__identity">
            <div className="account-menu__avatar" aria-hidden="true">
              {initial}
            </div>
            <div className="account-menu__identity-copy">
              <strong>{user.display_name}</strong>
              <span className="account-menu__handle" title={`@${user.handle}`}>
                @{user.handle}
              </span>
              <GuardedLink
                className="account-menu__identity-action"
                href={profileHref}
              >
                View profile
              </GuardedLink>
            </div>
          </div>
        ) : (
          <div className="account-menu__identity">
            <div className="account-menu__avatar" aria-hidden="true">
              {initial}
            </div>
            <p className="account-menu__identity-copy">
              <strong>{user.display_name}</strong>
              <span>Account setup not finished</span>
            </p>
          </div>
        )}
        <div className="account-menu__group">
          {state.session.status === "onboarding_required" ? (
            <GuardedLink className="account-menu__link" href="/onboarding">
              Finish account setup
            </GuardedLink>
          ) : null}
          {authenticated ? (
            <>
              <GuardedLink
                className="account-menu__link"
                href="/account/recipes?view=drafts"
              >
                My recipes
              </GuardedLink>
              <GuardedLink
                className="account-menu__link"
                href="/account/ingredient-requests"
              >
                Requests
              </GuardedLink>
            </>
          ) : null}
          <GuardedLink className="account-menu__link" href="/account/settings">
            Settings
          </GuardedLink>
        </div>
        {hasStaffTools ? (
          <div className="account-menu__group">
            <GuardedLink className="account-menu__link" href="/staff">
              Staff tools
            </GuardedLink>
          </div>
        ) : null}
        <SignOutAction
          key={user.id}
          expectedUserId={authenticated ? user.id : undefined}
          temporary={state.session.temporary}
        />
      </div>
    </details>
  );
}
