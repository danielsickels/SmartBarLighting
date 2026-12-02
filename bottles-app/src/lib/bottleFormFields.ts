import type { BarcodeRegistryData } from "../services/barcodeService";
import type { BottleImportResult } from "../services/bottleService";
import type { SpiritType } from "../services/spiritTypeService";

export interface BottleFormFields {
  name: string;
  brand: string;
  flavorProfile: string;
  capacity: number | "";
  spiritType: SpiritType | null;
}

export function resolveBottleFormFields(
  edits: Partial<BottleFormFields>,
  catalog: BarcodeRegistryData | null | undefined,
  analysis: BottleImportResult | undefined,
  spiritTypes: SpiritType[],
): BottleFormFields {
  const spiritName = catalog?.spirit_type_name || analysis?.spirit_type;
  return {
    name: catalog?.name || analysis?.name || "",
    brand: catalog?.brand || analysis?.brand || "",
    flavorProfile: catalog?.flavor_profile || analysis?.flavor_profile || "",
    capacity: catalog?.capacity_ml || analysis?.capacity_ml || "",
    spiritType: spiritTypes.find(type => type.name.toLowerCase() === spiritName?.toLowerCase()) ?? null,
    // An explicit edit, including clearing a field, survives a change of label or scan.
    ...edits,
  };
}
