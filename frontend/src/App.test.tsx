import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, test, vi } from "vitest";

import { App } from "./App";

function renderApp() {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <App />
    </QueryClientProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

test("names the unreachable dependency when the API returns 503", async () => {
  const body = { ready: false, dependencies: { mongodb: false, redis: true } };
  vi.stubGlobal("fetch", async () => Response.json(body, { status: 503 }));
  renderApp();
  expect(await screen.findByText("mongodb: unreachable")).toBeTruthy();
  expect(screen.getByText("redis: connected")).toBeTruthy();
});

test("says so when the API cannot be reached", async () => {
  vi.stubGlobal("fetch", async () => {
    throw new TypeError("Failed to fetch");
  });
  renderApp();
  expect(await screen.findByText("The API is unreachable.")).toBeTruthy();
});
