import { act, fireEvent, screen, within } from "@testing-library/react";
import { expect, it } from "vitest";
import { emptyOverview, openInternal } from "./test-session";

it("charge les utilisateurs et la matrice en parallèle et affiche les droits fournis par l’API", async () => {
  let releaseMatrix!: (response: Response) => void;
  const pending = new Promise<Response>((resolve) => { releaseMatrix = resolve; });
  const { fetch, token } = await openInternal("admin", (path) => {
    if (path === "/v1/dashboard/stream") {
      return new Response(new ReadableStream(), { headers: { "Content-Type": "text/event-stream" } });
    }
    if (path === "/v1/dashboard/overview") return Response.json(emptyOverview);
    if (path === "/v1/dashboard/access") return pending;
    if (path === "/v1/auth/users") return Response.json({
      items: [{ id: "operator-1", email: "operator@example.test", role: "ops" }],
    });
    throw new Error(`Requête inattendue : ${path}`);
  });
  fireEvent.click(screen.getByRole("tab", { name: "Accès et rôles" }));
  const users = await screen.findByRole("table", { name: "Utilisateurs" });
  expect(within(users).getByRole("row", { name: /operator@example.test.*ops/ })).toBeVisible();
  for (const endpoint of ["/v1/auth/users", "/v1/dashboard/access"]) {
    const request = fetch.mock.calls.find(([path]) => path === endpoint);
    expect(new Headers(request?.[1].headers).get("Authorization")).toBe(`Bearer ${token}`);
  }
  expect(screen.getByText("Chargement de la matrice des droits…")).toBeVisible();

  await act(async () => releaseMatrix(Response.json({
    roles: ["ops", "admin", "anonyme"],
    rows: [
      { action: "logistics.write", allowed: { admin: true, anonyme: false, ops: true } },
      { action: "catalog.read", allowed: { admin: true, anonyme: true, ops: true } },
    ],
  })));
  const matrix = screen.getByRole("table", { name: "Matrice des droits" });
  expect(within(matrix).getAllByRole("columnheader").map((cell) => cell.textContent))
    .toEqual(["Action", "ops", "admin", "anonyme"]);
  const logistics = within(matrix).getByRole("row", { name: /logistics.write/ });
  expect(within(logistics).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["Oui", "Oui", "Non"]);
  const catalog = within(matrix).getByRole("row", { name: /catalog.read/ });
  expect(within(catalog).getAllByRole("cell").map((cell) => cell.textContent)).toEqual(["Oui", "Oui", "Oui"]);
});
