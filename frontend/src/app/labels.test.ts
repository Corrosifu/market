import { describe, expect, it } from "vitest";
import { ATTRIBUTE_LABELS, CATEGORY_LABELS, VALUE_LABELS, attributeLabel, categoryLabel, valueLabel } from "./labels";

describe("libellés de catégories", () => {
  it("couvre exactement les catégories du catalogue", () => {
    // Identifiants = fichiers de services/catalog/schemas/*.json
    const ids = ["automotive", "baby", "bags_textiles", "beauty", "books", "clothing", "electronics", "furniture", "garden", "grocery", "health_household", "jewellery", "kitchen_dining", "lighting", "musical_instruments", "other_gifts", "pet_supplies", "seasonal", "shoes", "sports_outdoors", "stationery_craft", "storage", "tools_home_improvement", "toys", "video_games", "wall_art"];
    expect(Object.keys(CATEGORY_LABELS).sort()).toEqual([...ids].sort());
  });
  it("n'affiche aucun identifiant anglais brut", () => {
    for (const [id, label] of Object.entries(CATEGORY_LABELS)) {
      expect(label).not.toContain("_");
      expect(label).not.toBe(id);
    }
  });
  it("se replie sur un identifiant lisible", () => {
    expect(categoryLabel("kitchen_dining")).toBe("Cuisine et art de la table");
    expect(categoryLabel("new_thing")).toBe("new thing");
  });
  it("traduit les caractéristiques", () => {
    expect(Object.keys(ATTRIBUTE_LABELS)).toHaveLength(78);
    expect(attributeLabel("warranty_months")).toBe("Garantie (mois)");
    expect(attributeLabel("brand")).toBe("Marque");
    expect(attributeLabel("autre_cle")).toBe("autre cle");
  });
  it("traduit les valeurs à choix fermé", () => {
    expect(Object.keys(VALUE_LABELS).length).toBeGreaterThan(140);
    expect(valueLabel("machine_wash")).toBe("Lavable en machine");
    expect(valueLabel("valeur_libre")).toBe("valeur libre");
  });
});
