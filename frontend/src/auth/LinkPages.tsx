import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { request } from "../shared/api";
import { useResetSession } from "../shared/session";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";
import { AuthCard } from "./AuthCard";

function useLinkToken(path: "/auth/verify" | "/auth/set-password") {
  const token = useLocation().hash.slice(1);
  const navigate = useNavigate();
  const reset = useResetSession();
  return useMutation({
    mutationFn: (fields: { password?: string }) => request("POST", path, { token, ...fields }),
    onSuccess: async () => {
      await reset();
      navigate("/", { replace: true });
    },
  });
}

/** Needs a click, so email scanners that open links cannot use up the token. */
export function VerifyPage() {
  const verify = useLinkToken("/auth/verify");
  return (
    <AuthCard title="Finish signing in">
      <ErrorNote error={verify.error} />
      <Button className="w-full" disabled={verify.isPending} onClick={() => verify.mutate({})}>
        Sign in
      </Button>
      <Link to="/login" className="block text-sm text-indigo-700 underline">
        Back to sign in
      </Link>
    </AuthCard>
  );
}

export function SetPasswordPage() {
  const [password, setPassword] = useState("");
  const save = useLinkToken("/auth/set-password");
  return (
    <AuthCard title="Set your password">
      <form
        className="space-y-4"
        onSubmit={(event) => {
          event.preventDefault();
          save.mutate({ password });
        }}
      >
        <Field label="New password" hint="At least 12 characters">
          <input
            className={inputClass}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
            minLength={12}
            maxLength={128}
            required
          />
        </Field>
        <ErrorNote error={save.error} />
        <Button type="submit" className="w-full" disabled={save.isPending}>
          Save and sign in
        </Button>
      </form>
      <Link to="/login" className="block text-sm text-indigo-700 underline">
        Back to sign in
      </Link>
    </AuthCard>
  );
}
