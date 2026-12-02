/** Prepare a label photo for storage and vision. The scanner decodes its own original image. */
export async function prepareBottlePhoto(file: File): Promise<string> {
  if (file.type && !file.type.startsWith("image/")) {
    throw new Error("Please choose an image of the bottle label.");
  }
  if (file.size > 25 * 1024 * 1024) {
    throw new Error("Choose a photo smaller than 25 MB.");
  }

  const source = URL.createObjectURL(file);
  try {
    // The browser applies the photo's EXIF orientation when decoding the image.
    // Drawing its oriented pixels into a new JPEG also removes the old EXIF tag.
    const image = new Image();
    await new Promise<void>((resolve, reject) => {
      image.onload = () => resolve();
      image.onerror = () => reject(new Error("This photo could not be opened. Try a JPEG or PNG."));
      image.src = source;
    });
    const scale = Math.min(1, 1600 / Math.max(image.naturalWidth, image.naturalHeight));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.naturalWidth * scale));
    canvas.height = Math.max(1, Math.round(image.naturalHeight * scale));
    const context = canvas.getContext("2d");
    if (!context) throw new Error("This browser could not prepare the photo.");
    context.fillStyle = "#fff";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    const jpeg = canvas.toDataURL("image/jpeg", 0.88);
    if (!jpeg.startsWith("data:image/jpeg;base64,")) {
      throw new Error("The photo could not be converted to a JPEG.");
    }
    return jpeg;
  } finally {
    URL.revokeObjectURL(source);
  }
}
