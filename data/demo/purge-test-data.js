// Signature du produit créé par le test des droits du catalogue interne.
const testProduct = {
    title: "Produit de test S6",
    category: "books",
    "attributes.isbn": "9780000000002",
    provenance_kind: { $exists: false },
};

const products = db.getSiblingDB("market").getCollection("products");
print("Purge du catalogue local : fiches « Produit de test S6 » (livre d'essai).");
let count = 0;
for (const { _id } of products.find(testProduct, { _id: 1 }).toArray()) {
    const removed = products.findOneAndDelete({ _id, ...testProduct });
    if (removed) {
        print(`Supprimé : ${removed.title} (${removed._id}, ${removed.sku})`);
        count += 1;
    }
}
print(`${count} fiche(s) produit supprimée(s). Le stock éventuel de ces produits reste dans inventory (non supprimé).`);
