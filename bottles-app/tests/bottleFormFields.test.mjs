import assert from "node:assert/strict";
import test from "node:test";
import { resolveBottleFormFields } from "../src/lib/bottleFormFields.ts";

test("replacing or removing a photo keeps only current suggestions, catalog values and edits", () => {
  const rye = { id: 1, name: "Rye" };
  const gin = { id: 2, name: "Gin" };
  const types = [rye, gin];
  const edits = { brand: "My brand", capacity: "" };
  const catalog = { name: "Catalog name" };
  const first = { success: true, name: "First label", brand: "First brand", capacity_ml: 750, flavor_profile: "Spicy", spirit_type: "rye" };
  const second = { success: true, name: "Second label", capacity_ml: 700, spirit_type: "GIN" };

  assert.deepEqual(resolveBottleFormFields(edits, catalog, first, types), {
    name: "Catalog name", brand: "My brand", capacity: "", flavorProfile: "Spicy", spiritType: rye,
  });
  assert.deepEqual(resolveBottleFormFields(edits, catalog, undefined, types), {
    name: "Catalog name", brand: "My brand", capacity: "", flavorProfile: "", spiritType: null,
  });
  assert.deepEqual(resolveBottleFormFields(edits, catalog, second, types), {
    name: "Catalog name", brand: "My brand", capacity: "", flavorProfile: "", spiritType: gin,
  });
  assert.deepEqual(resolveBottleFormFields({ ...edits, spiritType: null }, null, second, types), {
    name: "Second label", brand: "My brand", capacity: "", flavorProfile: "", spiritType: null,
  });
});
