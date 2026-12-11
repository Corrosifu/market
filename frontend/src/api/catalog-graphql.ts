import { catalogGraphql } from "./graphql";

export interface ProductInput {
  title: string;
  category: string;
  priceGbp: string;
  initialStock: number;
  attributes: Record<string, unknown>;
}

export type ProductPatchInput = Partial<Omit<ProductInput, "initialStock">>;

type ProductId = { id: string };

export const productLookupQuery = `query ($id: ID!) {
  product(id: $id) {
    id
    title
    category
    description
    sku
    status
    price { amount currency }
    inStock
    attributes
  }
}`;

interface ProductLookup {
  product: (ProductId & {
    title: string;
    category: string;
    description: string | null;
    sku: string | null;
    status: string;
    price: { amount: string; currency: string } | null;
    inStock: boolean | null;
    attributes: Record<string, unknown>;
  }) | null;
}

export function lookupCatalogProduct(variables: ProductId, token: string, signal: AbortSignal) {
  return catalogGraphql<ProductLookup, ProductId>(productLookupQuery, variables, token, signal);
}

export async function createCatalogProduct(input: ProductInput, token: string) {
  const { createProduct } = await catalogGraphql<{ createProduct: ProductId }, { input: ProductInput }>(
    "mutation ($input: ProductInput!) { createProduct(input: $input) { id } }", { input }, token,
  );
  return createProduct.id;
}

export async function updateCatalogProduct(id: string, input: ProductPatchInput, token: string) {
  const { updateProduct } = await catalogGraphql<{ updateProduct: ProductId }, ProductId & { input: ProductPatchInput }>(
    "mutation ($id: ID!, $input: ProductPatchInput!) { updateProduct(id: $id, input: $input) { id } }",
    { id, input }, token,
  );
  return updateProduct.id;
}

const stateMutations = {
  archive: "mutation ($id: ID!) { archiveProduct(id: $id) { id status } }",
  restore: "mutation ($id: ID!) { restoreProduct(id: $id) { id status } }",
  delete: "mutation ($id: ID!) { deleteProduct(id: $id) }",
};

export async function changeCatalogProductState(id: string, action: keyof typeof stateMutations, token: string) {
  await catalogGraphql<object, ProductId>(stateMutations[action], { id }, token);
}
