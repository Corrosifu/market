import { request } from "./client";

interface GraphqlIssue {
  message: string;
  extensions?: { code?: string; fields?: { path: string; message: string }[] };
}

export class GraphqlError extends Error {
  constructor(public readonly issues: GraphqlIssue[]) {
    super(issues[0]?.message);
  }
}

export async function catalogGraphql<Data, Variables extends object>(
  query: string, variables: Variables, token: string, signal?: AbortSignal,
): Promise<Data> {
  const response = await request<{ data?: Data | null; errors?: GraphqlIssue[] }>("/v1/catalog/graphql", {
    method: "POST", token, signal, body: JSON.stringify({ query, variables }),
  });
  if (response.errors?.length) throw new GraphqlError(response.errors);
  if (response.data == null) throw new Error("Réponse GraphQL sans données.");
  return response.data;
}
