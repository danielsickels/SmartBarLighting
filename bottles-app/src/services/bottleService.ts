import getHeaders from "@/lib/utils";
import { API_ENDPOINTS } from "@/lib/config";

export interface Bottle {
  id: number;
  name: string;
  brand: string | null;
  flavor_profile: string | null;
  spirit_type_id: number;
  spirit_type?: { id: number; name: string };
  capacity_ml: number;
  image_url: string | null;
  barcode: string | null;
}

export interface BottleCreate {
  name: string;
  brand?: string;
  flavor_profile?: string;
  spirit_type_id: number;
  capacity_ml: number;
  image_url?: string;
  barcode?: string;
}

export interface BottleImportResult {
  success: boolean;
  // Bottle data (only present if success=true)
  name?: string;
  brand?: string;
  flavor_profile?: string;
  capacity_ml?: number;
  spirit_type?: string;
  // LLM response info
  llm_response?: string;
  error?: string;
}

export interface ImageUploadResult {
  success: boolean;
  url?: string;  // Short-lived display URL, also accepted when saving the bottle
  object_name?: string;  // MinIO object path
  error?: string;
}

export class BottlePhotoExpiredError extends Error {}

export const fetchBottle = async (id: number): Promise<Bottle | null> => {
  try {
    const headers = await getHeaders();
    const res = await fetch(`${API_ENDPOINTS.BOTTLES}/${id}`, {
      headers,
      cache: "no-store",
    });
    if (!res.ok) {
      throw new Error("Bottle not found");
    }
    return await res.json();
  } catch (error) {
    console.error("Error fetching bottle by ID:", error);
    return null;
  }
};

export const fetchBottleByName = async (
  name: string
): Promise<Bottle[] | null> => {
  try {
    const headers = await getHeaders();
    const res = await fetch(
      `${API_ENDPOINTS.BOTTLES}?name=${encodeURIComponent(name.trim())}`,
      {
        headers,
      }
    );
    if (!res.ok) {
      throw new Error("Bottle not found");
    }
    return await res.json();
  } catch (error) {
    console.error("Error fetching bottle by name:", error);
    return null;
  }
};

export const addBottle = async (bottle: BottleCreate): Promise<Bottle> => {
  try {
    const headers = await getHeaders();
    const res = await fetch(API_ENDPOINTS.BOTTLES, {
      method: "POST",
      headers,
      body: JSON.stringify(bottle),
    });

    if (!res.ok) {
      if (res.status === 409) {
        const error = await res.json();
        if (error.detail?.code === "photo_expired") {
          throw new BottlePhotoExpiredError("The photo upload expired. Retry the upload before saving.");
        }
      }
      throw new Error("Failed to add bottle");
    }

    return await res.json();
  } catch (error) {
    console.error("Error adding bottle:", error);
    throw error;
  }
};

export const updateBottle = async (id: number, bottle: Partial<BottleCreate>): Promise<Bottle> => {
  try {
    const headers = await getHeaders();
    const res = await fetch(`${API_ENDPOINTS.BOTTLES}/${id}`, {
      method: "PUT",
      headers,
      body: JSON.stringify(bottle),
    });

    if (!res.ok) {
      throw new Error("Failed to update bottle");
    }

    return await res.json();
  } catch (error) {
    console.error("Error updating bottle:", error);
    throw error;
  }
};

export const deleteBottle = async (id: number): Promise<void> => {
  try {
    const headers = await getHeaders();
    const res = await fetch(`${API_ENDPOINTS.BOTTLES}/${id}`, {
      method: "DELETE",
      headers,
    });

    if (!res.ok) {
      throw new Error("Failed to delete bottle");
    }
  } catch (error) {
    console.error("Error deleting bottle:", error);
    throw error;
  }
};

export const fetchAllBottles = async (
  skip: number = 0,
  limit: number = 1000
): Promise<Bottle[]> => {
  try {
    const headers = await getHeaders();
    const res = await fetch(
      `${API_ENDPOINTS.BOTTLES}?skip=${skip}&limit=${limit}`,
      {
        headers,
      }
    );
    if (!res.ok) {
      throw new Error("Failed to fetch bottles");
    }
    return await res.json();
  } catch (error) {
    console.error("Error fetching all bottles:", error);
    throw error;
  }
};

export const importBottleFromImage = async (
  objectName: string
): Promise<BottleImportResult> => {
  const headers = await getHeaders();
  const res = await fetch(API_ENDPOINTS.BOTTLE_IMPORT, {
    method: "POST",
    headers,
    body: JSON.stringify({ object_name: objectName }),
  });

  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || "Failed to analyze bottle image");
  }

  return await res.json();
};

/**
 * Upload a label as a draft. The object name identifies it for analysis and
 * its signed display URL can be submitted with the bottle to keep the photo.
 */
export const uploadBottleImage = async (
  imageBase64: string
): Promise<ImageUploadResult> => {
  const headers = await getHeaders();
  const res = await fetch(API_ENDPOINTS.BOTTLE_UPLOAD_IMAGE, {
    method: "POST",
    headers,
    body: JSON.stringify({ image_base64: imageBase64 }),
  });

  if (!res.ok) {
    const error = await res.json();
    throw new Error(error.detail || "Failed to upload image");
  }

  return await res.json();
};
