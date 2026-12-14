import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Navigate, useSearchParams } from "react-router";

import { request } from "../shared/api";
import { useMe, useResetSession } from "../shared/session";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";
import { AuthCard } from "./AuthCard";

type Action = "login" | "magic-link" | "password-reset";

const SSO_ERRORS: Record<string, string> = {
  not_configured: "Single sign-on is not set up for this organization.",
  provider: "Your sign-in provider did not answer as expected. Ask your administrator.",
  account: "You signed in, but there is no active account here for you. Ask your administrator.",
  email: "Your sign-in provider did not send a verified email address.",
  expired: "That sign-in took too long. Try again.",
  refused: "The sign-in was not completed.",
};

export function LoginPage() {
  const me = useMe();
  const reset = useResetSession();
  // Links in event emails carry the organization.
  const [params] = useSearchParams();
  const [organization, setOrganization] = useState(params.get("org") ?? "");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [needsName, setNeedsName] = useState(false);
  const failed = params.get("sso_error");

  function singleSignOn() {
    const name = organization.trim();
    setNeedsName(!name);
    if (name) window.location.assign(`/api/v1/auth/sso/start?organization=${encodeURIComponent(name)}`);
  }

  const submit = useMutation({
    mutationFn: (action: Action) =>
      request("POST", `/auth/${action}`, {
        organization,
        email,
        ...(action === "login" ? { password } : {}),
      }),
    onSuccess: (_, action) => (action === "login" ? reset() : undefined),
  });

  if (me.data) return <Navigate to="/" replace />;
  const linkSent = submit.isSuccess && submit.variables !== "login";

  return (
    <AuthCard title="Sign in">
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          // The email-link buttons submit this form too, so the browser checks the fields.
          const button = (event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement | null;
          submit.mutate((button?.value || "login") as Action);
        }}
      >
        <Field label="Organization" hint="The short name your administrator gave you">
          <input
            className={inputClass}
            value={organization}
            onChange={(event) => setOrganization(event.target.value)}
            autoComplete="organization"
            autoCapitalize="none"
            required
          />
        </Field>
        <Field label="Email">
          <input
            className={inputClass}
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            autoComplete="username"
            required
          />
        </Field>
        <Field label="Password" hint="Leave empty if you are asking for a link">
          <input
            className={inputClass}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
          />
        </Field>
        <ErrorNote error={submit.error} />
        {failed && SSO_ERRORS[failed] && !submit.error && (
          <p role="alert" className="rounded-md bg-red-50 px-3 py-2 text-sm text-red-800">
            {SSO_ERRORS[failed]}
          </p>
        )}
        {linkSent && (
          <p role="status" className="rounded-md bg-green-50 px-3 py-2 text-sm text-green-900">
            If that account exists, a link is on its way to its inbox.
          </p>
        )}
        <Button type="submit" value="login" className="w-full" disabled={submit.isPending}>
          Sign in
        </Button>
        <Button
          type="submit"
          value="magic-link"
          look="secondary"
          className="w-full"
          disabled={submit.isPending}
        >
          Email me a sign-in link
        </Button>
        <Button look="secondary" className="w-full" onClick={singleSignOn}>
          Use single sign-on
        </Button>
        {needsName && (
          <p role="alert" className="text-sm text-red-800">
            Enter your organization first.
          </p>
        )}
        <button
          type="submit"
          value="password-reset"
          className="text-sm text-indigo-700 underline"
          disabled={submit.isPending}
        >
          Forgot your password?
        </button>
      </form>
    </AuthCard>
  );
}
