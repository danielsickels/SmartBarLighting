"use client";

import { useCallback, useEffect, useId, useRef, useState } from "react";
import {
  Html5Qrcode,
  Html5QrcodeScannerState,
  Html5QrcodeSupportedFormats,
  type Html5QrcodeResult,
} from "html5-qrcode";
import type { BarcodeScan } from "../services/barcodeService";

interface BarcodeScannerProps {
  onScan: (scan: BarcodeScan) => void;
  onError?: (error: string) => void;
  onClose: () => void;
}

const scannerConfig = {
  formatsToSupport: [
    Html5QrcodeSupportedFormats.UPC_A,
    Html5QrcodeSupportedFormats.UPC_E,
    Html5QrcodeSupportedFormats.EAN_8,
    Html5QrcodeSupportedFormats.EAN_13,
    Html5QrcodeSupportedFormats.CODE_128,
    Html5QrcodeSupportedFormats.CODE_39,
    Html5QrcodeSupportedFormats.QR_CODE,
  ],
  verbose: false,
};

function cameraErrorMessage(error: unknown) {
  const message = String(error).toLowerCase();
  if (/notallowed|permission|not allowed/.test(message)) {
    return "Camera permission was denied. Allow camera access in your browser and retry.";
  }
  if (/notfound|not found|no camera|overconstrained/.test(message)) {
    return "This camera is unavailable. Try another camera or choose a photo.";
  }
  if (/notreadable|could not start video/.test(message)) {
    return "The camera is busy. Close any other camera app and retry.";
  }
  return "Could not start the camera. Retry or choose a photo of the code.";
}

// A tightly cropped square code can fail the library's still-image decoder.
// Retry the original pixels in a landscape frame with a white quiet zone.
async function frameCodePhoto(file: File): Promise<File> {
  const image = new Image();
  const url = URL.createObjectURL(file);
  try {
    image.src = url;
    await image.decode();
    const scale = Math.min(1, 1600 / Math.max(image.naturalWidth, image.naturalHeight));
    const width = Math.max(1, Math.round(image.naturalWidth * scale));
    const height = Math.max(1, Math.round(image.naturalHeight * scale));
    const margin = Math.ceil(Math.max(width, height) * 0.15);
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(width, Math.ceil(height * 4 / 3)) + 2 * margin;
    canvas.height = height + 2 * margin;
    const context = canvas.getContext("2d");
    if (!context) throw new Error("Cannot prepare code photo");
    context.fillStyle = "white";
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, (canvas.width - width) / 2, margin, width, height);
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
    if (!blob) throw new Error("Cannot encode code photo");
    return new File([blob], "barcode.png", { type: "image/png" });
  } finally {
    URL.revokeObjectURL(url);
  }
}

async function releaseCamera(scanner: Html5Qrcode) {
  const state = scanner.getState();
  if (state === Html5QrcodeScannerState.SCANNING || state === Html5QrcodeScannerState.PAUSED) {
    await scanner.stop();
  }
}

export default function BarcodeScanner({ onScan, onError, onClose }: BarcodeScannerProps) {
  const viewfinderId = useId();
  const fileInputRef = useRef<HTMLInputElement>(null);
  const scannerRef = useRef<Html5Qrcode | null>(null);
  const cameraCleanup = useRef<Promise<void>>(Promise.resolve());
  const finished = useRef(false);
  const callbacks = useRef({ onScan, onError });
  const [camera, setCamera] = useState<{ deviceId?: string } | null>({});
  const [cameraReady, setCameraReady] = useState(false);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [activeDevice, setActiveDevice] = useState("");
  const [torchSupported, setTorchSupported] = useState(false);
  const [torchOn, setTorchOn] = useState(false);
  const [showNoReadHint, setShowNoReadHint] = useState(false);
  const [readingFile, setReadingFile] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);

  useEffect(() => {
    callbacks.current = { onScan, onError };
  }, [onScan, onError]);

  const accept = useCallback((result: Html5QrcodeResult) => {
    if (finished.current || !result.decodedText) return;
    finished.current = true;
    setCamera(null);
    callbacks.current.onScan({
      rawValue: result.decodedText,
      format: result.result.format?.formatName ?? "UNKNOWN",
    });
  }, []);

  useEffect(() => {
    finished.current = false;
    const pauseWhenHidden = () => {
      if (document.hidden) setCamera(null);
    };
    document.addEventListener("visibilitychange", pauseWhenHidden);
    return () => {
      finished.current = true;
      document.removeEventListener("visibilitychange", pauseWhenHidden);
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    let scanner: Html5Qrcode | undefined;
    let hintTimer: ReturnType<typeof setTimeout> | undefined;
    setCameraReady(false);
    setTorchOn(false);
    setTorchSupported(false);
    setShowNoReadHint(false);
    setErrorMessage(null);
    if (!camera) return;

    // Serialize lens switches, including a close while permission is still pending.
    const started = cameraCleanup.current.then(async () => {
      if (cancelled) return;
      try {
        if (!window.isSecureContext) throw new Error("Open this page over HTTPS to use the camera.");
        if (!navigator.mediaDevices?.getUserMedia) throw new Error("Camera access is unavailable in this browser.");

        scanner = new Html5Qrcode(viewfinderId, scannerConfig);
        await scanner.start(
          camera.deviceId || { facingMode: "environment" },
          { fps: 10 },
          (_text, result) => {
            if (!cancelled) accept(result);
          },
          () => {} // A frame without a readable code is normal.
        );
        if (cancelled || finished.current) return;
        scannerRef.current = scanner;
        setCameraReady(true);
        setActiveDevice(scanner.getRunningTrackSettings().deviceId ?? "");
        hintTimer = setTimeout(() => setShowNoReadHint(true), 6000);

        // Extra camera controls are optional on mobile browsers.
        try {
          setTorchSupported(scanner.getRunningTrackCameraCapabilities().torchFeature().isSupported());
        } catch { /* torch unavailable */ }
        try {
          void scanner.applyVideoConstraints({
            advanced: [{ focusMode: "continuous" } as MediaTrackConstraintSet],
          }).catch(() => {});
        } catch { /* focus controls unavailable */ }
        void navigator.mediaDevices.enumerateDevices?.().then((available) => {
          if (!cancelled) setDevices(available.filter((device) => device.kind === "videoinput" && device.deviceId));
        }).catch(() => {});
      } catch (err) {
        if (cancelled || finished.current) return;
        const message = !window.isSecureContext
          ? "Open this page over HTTPS to use the camera."
          : cameraErrorMessage(err);
        setCameraReady(false);
        setErrorMessage(message);
        callbacks.current.onError?.(message);
      }
    });

    return () => {
      cancelled = true;
      clearTimeout(hintTimer);
      scannerRef.current = null;
      cameraCleanup.current = started.then(async () => {
        if (scanner) await releaseCamera(scanner);
      }).catch(() => {});
    };
  }, [camera, viewfinderId, accept]);

  function close() {
    finished.current = true;
    setCamera(null);
    onClose();
  }

  async function toggleTorch() {
    const scanner = scannerRef.current;
    if (!scanner) return;
    try {
      await scanner.getRunningTrackCameraCapabilities().torchFeature().apply(!torchOn);
      if (scannerRef.current === scanner) setTorchOn(!torchOn);
    } catch {
      if (scannerRef.current === scanner) setTorchSupported(false);
    }
  }

  function choosePhoto() {
    setFileError(null);
    setCamera(null);
    // Open synchronously so iOS retains the tap's user activation.
    fileInputRef.current?.click();
  }

  async function readPhoto(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (!file) return;
    if (file.type && !file.type.startsWith("image/")) {
      setFileError("Choose an image of the barcode or QR code.");
      return;
    }
    setReadingFile(true);
    setFileError(null);

    // The decoder needs its element until image.onload, even if the modal closes.
    const host = document.createElement("div");
    host.hidden = true;
    host.id = viewfinderId + "-photo";
    document.body.appendChild(host);
    try {
      const scanner = new Html5Qrcode(host.id, scannerConfig);
      let result: Html5QrcodeResult;
      try {
        result = await scanner.scanFileV2(file, false);
      } catch {
        if (finished.current) return;
        result = await scanner.scanFileV2(await frameCodePhoto(file), false);
      }
      accept(result);
    } catch {
      if (!finished.current) {
        setFileError("No readable code found in the photo. Try a closer shot with less glare.");
      }
    } finally {
      host.remove();
      if (!finished.current) setReadingFile(false);
    }
  }

  return (
    <div role="dialog" aria-modal="true" aria-label="Scan barcode or QR code"
      className="fixed inset-0 z-[100] flex items-center justify-center p-4 bg-black/90">
      <div className="relative bg-gray-900 rounded-xl max-w-md w-full max-h-full overflow-y-auto">
        <div className="flex justify-between items-center p-4 border-b border-gray-700">
          <h3 className="text-lg font-bold text-amber-500">Scan barcode or QR code</h3>
          <button type="button" onClick={close} aria-label="Close scanner"
            className="w-10 h-10 text-gray-400 hover:text-white text-xl rounded-lg">×</button>
        </div>

        <div className="relative bg-black min-h-[200px]">
          <div id={viewfinderId} className="w-full" />
          {camera && cameraReady && torchSupported && (
            <button type="button" onClick={toggleTorch} aria-pressed={torchOn}
              className="absolute bottom-3 right-3 rounded-lg px-3 py-2 bg-black/80 text-amber-300 text-sm">
              {torchOn ? "Turn torch off" : "Turn torch on"}
            </button>
          )}
          {(!camera || !cameraReady) && (
            <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-black/70 p-6 text-center">
              <p role="status" className="text-gray-200 text-sm">
                {errorMessage || (camera ? "Starting camera…" : "Live camera paused")}
              </p>
              {(!camera || errorMessage) && (
                <button type="button" disabled={readingFile} onClick={() => setCamera({})}
                  className="px-4 py-2 bg-amber-500 text-black rounded-lg text-sm disabled:opacity-60">
                  {errorMessage ? "Retry camera" : "Resume live scan"}
                </button>
              )}
            </div>
          )}
        </div>

        <div className="p-4 border-t border-gray-700 space-y-3">
          {camera && devices.length > 1 && (
            <label className="flex items-center gap-2 text-gray-200 text-sm">
              Camera
              <select value={camera.deviceId ?? activeDevice} disabled={!cameraReady && !errorMessage}
                onChange={(event) => setCamera({ deviceId: event.target.value })}
                className="min-w-0 flex-1 rounded bg-gray-800 p-2">
                <option value="">Automatic</option>
                {devices.map((device, index) => (
                  <option key={device.deviceId} value={device.deviceId}>{device.label || "Camera " + (index + 1)}</option>
                ))}
              </select>
            </label>
          )}
          <p role="status" className="text-gray-300 text-sm text-center">
            {cameraReady && showNoReadHint
              ? "No code read yet. Tilt the bottle to reduce glare, switch cameras or try a still photo."
              : "Keep the entire barcode or QR code in view and hold steady."}
          </p>
          <input ref={fileInputRef} type="file" accept="image/*" onChange={readPhoto} className="hidden" />
          <button type="button" disabled={readingFile} onClick={choosePhoto}
            className="w-full px-4 py-2.5 rounded-lg bg-blue-600/80 hover:bg-blue-600 disabled:opacity-60 text-white text-sm">
            {readingFile ? "Reading photo…" : "Scan code from photo"}
          </button>
          {fileError && <p role="alert" className="text-red-400 text-sm text-center">{fileError}</p>}
        </div>
      </div>
    </div>
  );
}
