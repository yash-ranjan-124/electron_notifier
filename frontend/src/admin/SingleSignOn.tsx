import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { request } from "../shared/api";
import type { SsoSettings } from "../shared/types";
import { Button, ErrorNote, Field, inputClass } from "../shared/ui";

export function SingleSignOn() {
  const sso = useQuery({
    queryKey: ["sso"],
    queryFn: () => request<SsoSettings>("GET", "/org/sso"),
  });
  if (sso.error) return <ErrorNote error={sso.error} />;
  if (!sso.data) return <p>Loading single sign-on…</p>;
  return <SsoForm settings={sso.data} />;
}

function SsoForm({ settings }: { settings: SsoSettings }) {
  const client = useQueryClient();
  const [issuer, setIssuer] = useState(settings.issuer);
  const [clientId, setClientId] = useState(settings.client_id);
  const [secret, setSecret] = useState("");
  const [required, setRequired] = useState(settings.required);
  const save = useMutation({
    mutationFn: () =>
      request<SsoSettings>("PUT", "/org/sso", {
        issuer,
        client_id: clientId,
        client_secret: secret || undefined,
        required,
      }),
    onSuccess: (saved) => {
      setSecret("");
      client.setQueryData(["sso"], saved);
    },
  });
  const remove = useMutation({
    mutationFn: () => request("DELETE", "/org/sso"),
    onSuccess: () => {
      setIssuer("");
      setClientId("");
      setSecret("");
      setRequired(false);
      save.reset();
      return client.invalidateQueries({ queryKey: ["sso"] });
    },
  });

  return (
    <form
      className="space-y-5"
      aria-label="Single sign-on"
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate();
      }}
    >
      <h2 className="text-xl font-semibold">Single sign-on</h2>
      <p className="text-sm text-slate-600">
        Let people sign in through your own OpenID Connect provider, such as Entra ID, Okta or
        Google. Register an application there with this redirect address:{" "}
        <code className="break-all">{settings.redirect_uri}</code>
      </p>
      <Field label="Issuer address" hint="Exactly as the provider shows it, starting with https://">
        <input
          className={inputClass}
          type="url"
          value={issuer}
          onChange={(event) => setIssuer(event.target.value)}
          required
        />
      </Field>
      <Field label="Client ID">
        <input
          className={inputClass}
          value={clientId}
          onChange={(event) => setClientId(event.target.value)}
          required
        />
      </Field>
      <Field
        label="Client secret"
        hint={settings.configured ? "Leave empty to keep the saved one" : undefined}
      >
        <input
          className={inputClass}
          type="password"
          autoComplete="off"
          value={secret}
          onChange={(event) => setSecret(event.target.value)}
          required={!settings.configured}
        />
      </Field>
      <label className="flex items-start gap-2 text-sm">
        <input
          type="checkbox"
          className="mt-1"
          checked={required}
          onChange={(event) => setRequired(event.target.checked)}
        />
        <span>
          Require it for employees and event managers. Administrators can still use a password, so a
          mistake here cannot lock you out.
        </span>
      </label>
      <ErrorNote error={save.error ?? remove.error} />
      {save.isSuccess && (
        <p role="status" className="text-sm text-green-800">
          Single sign-on saved.
        </p>
      )}
      <div className="flex gap-3">
        <Button type="submit" disabled={save.isPending}>
          Save single sign-on
        </Button>
        {settings.configured && (
          <Button
            look="danger"
            disabled={remove.isPending}
            onClick={() => {
              if (window.confirm("Switch off single sign-on?")) remove.mutate();
            }}
          >
            Switch off
          </Button>
        )}
      </div>
    </form>
  );
}
