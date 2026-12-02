import { useState, useEffect, useRef, useCallback } from "react";
import toast from "react-hot-toast";
import {
  addBottle,
  updateBottle,
  importBottleFromImage,
  uploadBottleImage,
  Bottle,
  BottleImportResult,
  BottlePhotoExpiredError,
} from "../services/bottleService";
import {
  lookupBarcode,
  registerBarcode,
  BarcodeLookupResponse,
  BarcodeScan,
} from "../services/barcodeService";
import { prepareBottlePhoto } from "../lib/prepareBottlePhoto";
import { resolveBottleFormFields, type BottleFormFields } from "../lib/bottleFormFields";
import SpiritTypeSelect from "./SpiritTypeSelect";
import BarcodeScanner from "./BarcodeScanner";
import PageHeader from "./PageHeader";
import ActionButton from "./ActionButton";
import {
  fetchAllSpiritTypes,
  SpiritType,
} from "../services/spiritTypeService";

interface AddBottleFormProps {
  editBottle?: Bottle | null;
  onEditComplete?: () => void;
}

type StepKey = "scan" | "photo" | "review";

interface Step {
  key: StepKey;
  label: string;
  icon: string;
  description: string;
}

const STEPS: Step[] = [
  { key: "scan", label: "Scan", icon: "📱", description: "Scan barcode" },
  { key: "photo", label: "Photo", icon: "📸", description: "Capture image" },
  { key: "review", label: "Review", icon: "✅", description: "Review & save" },
];

type PhotoDraft = {
  file: File;
  analyze: boolean;
  preview: string | null;
  stored: { objectName: string; url: string } | null;
  stage: "uploading" | "uploadError" | "analyzing" | "analysisError" | "ready";
  error?: string;
  analysis?: BottleImportResult;
};

const AddBottleForm = ({ editBottle, onEditComplete }: AddBottleFormProps) => {
  const [edits, setEdits] = useState<Partial<BottleFormFields>>(() => editBottle ? {
    name: editBottle.name, brand: editBottle.brand ?? "", flavorProfile: editBottle.flavor_profile ?? "",
    capacity: editBottle.capacity_ml ?? "", spiritType: editBottle.spirit_type ?? null,
  } : {});
  const [currentStep, setCurrentStep] = useState<StepKey>(editBottle ? "review" : "scan");
  const [showScanner, setShowScanner] = useState(false);
  const [scan, setScan] = useState<BarcodeScan | null>(null);
  const [barcodeSkipped, setBarcodeSkipped] = useState(false);
  const [lookup, setLookup] = useState<BarcodeLookupResponse | null>(null);
  const [lookupPending, setLookupPending] = useState(false);
  const [lookupFailed, setLookupFailed] = useState(false);
  const [shareProduct, setShareProduct] = useState(false);
  const [photo, setPhoto] = useState<PhotoDraft | null>(null);
  const [isSaving, setIsSaving] = useState(false);
  const [cachedSpiritTypes, setCachedSpiritTypes] = useState<SpiritType[]>([]);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const fileInputNoAiRef = useRef<HTMLInputElement>(null);
  const lookupVersion = useRef(0);
  const photoVersion = useRef(0);
  const saving = useRef(false);
  const isEditMode = !!editBottle;
  const scannedBarcode = scan?.rawValue || editBottle?.barcode || null;
  const barcodeFound = !!lookup?.found;
  const imagePreview = photo?.preview || editBottle?.image_url || null;
  const importResult = photo?.analysis;
  const aiAnalysisSkipped = !!photo?.stored && photo.stage === "ready" && !photo.analysis;
  const busyPhoto = photo?.stage === "analyzing" || photo?.stage === "uploading";
  const canShare = lookup?.kind === "product" && !!lookup.gtin && !barcodeFound;
  const photoOptional = barcodeFound || lookupFailed || isEditMode;
  const { name, brand, flavorProfile, capacity, spiritType } = resolveBottleFormFields(
    edits, lookup?.data, importResult, cachedSpiritTypes,
  );

  useEffect(() => {
    let active = true;
    fetchAllSpiritTypes().then(types => {
      if (active) setCachedSpiritTypes(types);
    }).catch(error => console.error("Error fetching spirit types:", error));
    return () => {
      active = false;
      lookupVersion.current++;
      photoVersion.current++;
    };
  }, []);

  function editFields(change: Partial<BottleFormFields>) {
    setEdits(current => ({ ...current, ...change }));
  }

  function clearBarcode() {
    lookupVersion.current++;
    setScan(null);
    setBarcodeSkipped(false);
    setLookup(null);
    setLookupFailed(false);
    setLookupPending(false);
    setShareProduct(false);
  }

  function skipBarcode() {
    clearBarcode();
    setBarcodeSkipped(true);
    setCurrentStep("photo");
  }

  async function handleBarcodeScan(value: BarcodeScan) {
    const version = ++lookupVersion.current;
    setShowScanner(false);
    setScan(value);
    setBarcodeSkipped(false);
    setLookupPending(true);
    setLookupFailed(false);
    setLookup(null);
    setShareProduct(false);
    try {
      const result = await lookupBarcode(value);
      if (version !== lookupVersion.current) return;
      setLookup(result);
      if (result.found && result.data) {
        toast.success("Product found. Review and save your bottle.");
        setCurrentStep("review");
      } else if (result.kind === "product") {
        toast.success("Code read. This product is new to the catalog.");
        setCurrentStep("photo");
      }
    } catch {
      if (version === lookupVersion.current) setLookupFailed(true);
    } finally {
      if (version === lookupVersion.current) setLookupPending(false);
    }
  }

  function clearPhoto() {
    photoVersion.current++;
    setPhoto(null);
  }

  async function analyzePhoto(draft: PhotoDraft, version: number) {
    if (!draft.stored) return;
    setPhoto({ ...draft, stage: "analyzing", error: undefined });
    try {
      const analysis = await importBottleFromImage(draft.stored.objectName);
      if (version !== photoVersion.current) return;
      if (!analysis.success) throw new Error(analysis.error || "Label analysis failed.");
      setPhoto({ ...draft, stage: "ready", analysis, error: undefined });
      setCurrentStep(step => step === "photo" ? "review" : step);
    } catch (error) {
      if (version !== photoVersion.current) return;
      setPhoto({ ...draft, stage: "analysisError",
        error: error instanceof Error ? error.message : "Label analysis failed." });
    }
  }

  async function uploadPhoto(file: File, analyze: boolean, retryDraft?: PhotoDraft) {
    const version = ++photoVersion.current;
    const draft: PhotoDraft = {
      file, analyze, preview: retryDraft?.preview ?? null, analysis: retryDraft?.analysis,
      stored: null, stage: "uploading",
    };
    setPhoto({ ...draft });
    try {
      draft.preview ??= await prepareBottlePhoto(file);
      if (version !== photoVersion.current) return;
      setPhoto({ ...draft });
      const result = await uploadBottleImage(draft.preview.slice(draft.preview.indexOf(",") + 1));
      if (version !== photoVersion.current) return;
      if (!result.success || !result.url || !result.object_name) {
        throw new Error(result.error || "Photo upload failed.");
      }
      draft.stored = { objectName: result.object_name, url: result.url };
      if (analyze && !draft.analysis) {
        await analyzePhoto(draft, version);
      } else {
        setPhoto({ ...draft, stage: "ready" });
        setCurrentStep(step => step === "photo" ? "review" : step);
      }
    } catch (error) {
      if (version !== photoVersion.current) return;
      setPhoto({ ...draft, stage: "uploadError",
        error: error instanceof Error ? error.message : "Photo upload failed." });
    }
  }

  function handleFileSelect(event: React.ChangeEvent<HTMLInputElement>, analyze: boolean) {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) void uploadPhoto(file, analyze);
  }

  function handleDrop(event: React.DragEvent<HTMLDivElement>, analyze: boolean) {
    event.preventDefault();
    const file = event.dataTransfer.files[0];
    if (file) void uploadPhoto(file, analyze);
  }

  const handleScannerError = useCallback((error: string) => toast.error(error), []);
  const handleScannerClose = useCallback(() => setShowScanner(false), []);

  function resetFlow() {
    clearBarcode();
    clearPhoto();
    setEdits({});
    setCurrentStep("scan");
    setShowScanner(false);
  }

  function isStepComplete(step: StepKey) {
    if (step === "scan") return !!scan || barcodeSkipped;
    if (step === "photo") return !!photo?.stored || (photoOptional && !photo);
    return !!name.trim() && !!spiritType && Number(capacity) > 0;
  }

  async function handleSubmit() {
    if (saving.current || busyPhoto || lookupPending) return;
    if (!isEditMode && !photo?.stored && (photo || !photoOptional)) {
      toast.error(photo ? "Retry the photo upload or remove the photo." : "Add a bottle photo before saving.");
      setCurrentStep("photo");
      return;
    }
    if (!name.trim() || !spiritType || !Number.isInteger(capacity) || Number(capacity) <= 0) {
      toast.error("Enter a name, spirit type and a positive whole-number capacity.");
      return;
    }

    saving.current = true;
    setIsSaving(true);
    const details = {
      name: name.trim(), brand: brand.trim(), flavor_profile: flavorProfile.trim(),
      spirit_type_id: spiritType.id, capacity_ml: Number(capacity),
    };
    const toastId = toast.loading(isEditMode ? "Updating bottle..." : "Adding bottle...");
    try {
      if (editBottle) {
        await updateBottle(editBottle.id, details);
        toast.success("Bottle updated.", { id: toastId });
        onEditComplete?.();
        return;
      }
      // Keep unrelated QR content out of inventory and product contributions.
      const isProduct = lookup?.kind === "product" || lookup?.kind === "conflict" || lookup?.found;
      const offlineRetailCode = lookupFailed && scan && ["UPC_A", "UPC_E", "EAN_8", "EAN_13"].includes(scan.format);
      const barcode = isProduct || offlineRetailCode ? scan?.rawValue : undefined;
      await addBottle({ ...details, barcode, image_url: photo?.stored?.url });
      if (shareProduct && canShare && scan) {
        try {
          const productCode = scan.format === "QR_CODE" && lookup?.gtin
            ? { barcode: lookup.gtin, format: "GTIN14" }
            : { barcode: scan.rawValue, format: scan.format };
          await registerBarcode({
            ...productCode, name: details.name,
            brand: details.brand, flavor_profile: details.flavor_profile,
            capacity_ml: details.capacity_ml, spirit_type_name: spiritType.name,
          });
          toast.success("Bottle saved and product shared.", { id: toastId });
        } catch {
          toast.error("Bottle saved. The catalog contribution failed.", { id: toastId });
        }
      } else {
        toast.success("Bottle saved.", { id: toastId });
      }
      resetFlow();
    } catch (error) {
      if (error instanceof BottlePhotoExpiredError && photo) {
        setPhoto({ ...photo, stored: null, stage: "uploadError", error: error.message });
        setCurrentStep("photo");
        toast.error(error.message, { id: toastId });
      } else {
        toast.error("Bottle could not be saved. Your details are still here.", { id: toastId });
      }
    } finally {
      saving.current = false;
      setIsSaving(false);
    }
  }

  const goToStep = (step: StepKey) => setCurrentStep(step);

  // Get current step index
  const currentStepIndex = STEPS.findIndex(s => s.key === currentStep);

  // Render the step slider/indicator
  const renderStepSlider = () => {
    if (isEditMode) return null;

    return (
      <div className="w-full mb-6">
        {/* Step tabs */}
        <div className="flex items-center justify-between bg-gray-800/50 rounded-xl p-1">
          {STEPS.map((step, index) => {
            const isActive = currentStep === step.key;
            const isComplete = isStepComplete(step.key);
            
            return (
              <button
                key={step.key}
                onClick={() => goToStep(step.key)}
                className={`flex-1 flex items-center justify-center gap-2 py-3 px-2 rounded-lg transition-all ${
                  isActive
                    ? "bg-amber-500/20 text-amber-400 shadow-lg"
                    : isComplete
                    ? "text-emerald-400 hover:bg-gray-700/50"
                    : "text-gray-400 hover:bg-gray-700/50"
                }`}
              >
                <span className="text-xl">{isComplete && !isActive ? "✓" : step.icon}</span>
                <span className="hidden sm:inline text-sm font-medium">{step.label}</span>
              </button>
            );
          })}
        </div>

        {/* Progress bar */}
        <div className="mt-2 h-1 bg-gray-700 rounded-full overflow-hidden">
          <div
            className="h-full bg-gradient-to-r from-amber-500 to-amber-400 transition-all duration-300"
            style={{ width: `${((currentStepIndex + 1) / STEPS.length) * 100}%` }}
          />
        </div>
      </div>
    );
  };

  // Render step content
  const renderStepContent = () => {
    switch (currentStep) {
      case "scan":
        return (
          <div className="space-y-4">
            {/* Current barcode status */}
            {scannedBarcode ? (
              <div className="flex items-center gap-3 p-4 bg-emerald-900/20 rounded-xl border border-emerald-500/30">
                <span className="text-3xl">✅</span>
                <div className="flex-1">
                  <p className="text-emerald-400 font-medium">{scan?.format} read</p>
                  <code className="break-all text-amber-400 font-mono">{scannedBarcode}</code>
                  <p role="status" className="text-gray-300 text-sm mt-1">
                    {lookupPending ? "Checking the product catalog…" :
                     lookupFailed ? "Catalog unavailable. Your scanned value is still here." :
                     barcodeFound ? "Product found. Review and save your bottle." :
                     lookup?.kind === "content" ? "This code contains text or a link. You can continue with bottle details." :
                     lookup?.kind === "conflict" ? "Catalog records disagree about this code. Review the bottle manually." :
                     lookup?.kind === "unrecognized" ? "This code could not be verified as a retail product." :
                     "Product is not yet in the catalog."}
                  </p>
                  {lookupFailed && scan && (
                    <div className="flex gap-4 mt-2 text-sm underline">
                      <button type="button" onClick={() => void handleBarcodeScan(scan)}>Retry lookup</button>
                      <button type="button" onClick={() => goToStep("review")}>Continue manually</button>
                    </div>
                  )}
                </div>
                <button
                  onClick={clearBarcode}
                  className="text-gray-400 hover:text-white p-2 hover:bg-gray-700 rounded-lg transition-colors"
                  title="Scan a different barcode"
                >
                  🔄
                </button>
              </div>
            ) : barcodeSkipped ? (
              <div className="flex items-center gap-3 p-4 bg-gray-800/50 rounded-xl border border-gray-600">
                <div className="flex flex-col items-center justify-center w-12">
                  {/* Barcode placeholder icon */}
                  <svg className="w-8 h-8 text-gray-500" fill="currentColor" viewBox="0 0 24 24">
                    <path d="M2 4h2v16H2V4zm4 0h1v16H6V4zm3 0h2v16H9V4zm4 0h1v16h-1V4zm3 0h2v16h-2V4zm4 0h2v16h-2V4z" opacity="0.3"/>
                  </svg>
                </div>
                <div className="flex-1">
                  <p className="text-gray-400 font-medium">No Barcode</p>
                  <p className="text-gray-500 text-sm">Barcode scan was skipped</p>
                </div>
                <button
                  onClick={clearBarcode}
                  className="text-gray-400 hover:text-white p-2 hover:bg-gray-700 rounded-lg transition-colors"
                  title="Scan a barcode instead"
                >
                  🔄
                </button>
              </div>
            ) : (
              <div className="border-2 border-dashed border-blue-500/50 rounded-xl p-8 text-center bg-blue-500/5">
                <div className="text-5xl mb-4">📱</div>
                <h3 className="text-xl font-bold text-blue-400 mb-2">Scan Bottle Barcode</h3>
                <p className="text-gray-400 mb-4">
                  Scan the barcode to check if this bottle is already in our database.
                </p>
                <div className="flex flex-col gap-3 items-center">
                  <ActionButton
                    onClick={() => setShowScanner(true)}
                    variant="confirm"
                    size="lg"
                  >
                    Open Scanner
                  </ActionButton>
                  <button
                    onClick={skipBarcode}
                    className="text-gray-500 hover:text-gray-400 text-sm underline"
                  >
                    Skip - bottle has no barcode
                  </button>
                </div>
              </div>
            )}

            {/* Navigation */}
            <div className="flex justify-end">
              <ActionButton
                onClick={() => goToStep(barcodeFound ? "review" : "photo")}
                disabled={lookupPending}
                variant="confirm"
              >
                {barcodeFound ? "Review bottle →" : "Next: Photo →"}
              </ActionButton>
            </div>
          </div>
        );

      case "photo":
        return (
          <div className="space-y-4">
            {/* Show barcode status reminder */}
            {!scannedBarcode && !barcodeSkipped && (
              <div className="flex items-center gap-3 p-3 bg-yellow-900/20 rounded-lg border border-yellow-500/30">
                <span className="text-xl">⚠️</span>
                <p className="text-yellow-400 text-sm flex-1">
                  Don&apos;t forget to scan the barcode!
                </p>
                <button
                  onClick={() => goToStep("scan")}
                  className="text-yellow-400 hover:text-yellow-300 text-sm underline"
                >
                  Go back
                </button>
              </div>
            )}
            {barcodeSkipped && (
              <div className="flex items-center gap-3 p-3 bg-gray-800/50 rounded-lg border border-gray-600">
                <div className="flex items-center gap-2">
                  <svg className="w-5 h-5 text-gray-500" fill="currentColor" viewBox="0 0 24 24">
                    <path d="M2 4h2v16H2V4zm4 0h1v16H6V4zm3 0h2v16H9V4zm4 0h1v16h-1V4zm3 0h2v16h-2V4zm4 0h2v16h-2V4z" opacity="0.3"/>
                  </svg>
                  <span className="text-gray-500 text-sm">No barcode</span>
                </div>
                <button
                  onClick={() => goToStep("scan")}
                  className="text-gray-500 hover:text-gray-400 text-sm underline ml-auto"
                >
                  Add one?
                </button>
              </div>
            )}

            {photo ? (
              <div className="space-y-3 border border-gray-700 rounded-xl p-4 bg-gray-800/50">
                {imagePreview && <img src={imagePreview} alt="Bottle label" className="max-h-44 rounded-lg" />}
                <p role="status" className="text-amber-300">
                  {photo.stage === "uploading" && "Preparing and uploading your photo…"}
                  {photo.stage === "analyzing" && "Photo saved. Analyzing its label…"}
                  {photo.stage === "uploadError" && "Photo upload failed."}
                  {photo.stage === "analysisError" && "Photo saved. Label analysis failed."}
                  {photo.stage === "ready" && (importResult?.success ? "Photo analyzed." : "Photo saved.")}
                </p>
                {photo.error && <p className="text-red-300 text-sm">{photo.error}</p>}
                {importResult?.llm_response && (
                  <details className="text-gray-400 text-sm">
                    <summary>View AI response</summary>
                    <p className="whitespace-pre-wrap">{importResult.llm_response}</p>
                  </details>
                )}
                <div className="flex flex-wrap gap-4 text-sm text-amber-300 underline">
                  {photo.stage === "uploadError" && (
                    <button onClick={() => void uploadPhoto(photo.file, photo.analyze, photo)}>Retry upload</button>
                  )}
                  {photo.stored && !importResult?.success && !busyPhoto && (
                    <button onClick={() => void analyzePhoto(photo, ++photoVersion.current)}>
                      {photo.stage === "analysisError" ? "Retry analysis" : "Analyze this label"}
                    </button>
                  )}
                  {photo.stage === "analysisError" && (
                    <button onClick={() => {
                      setPhoto({ ...photo, stage: "ready", error: undefined });
                      goToStep("review");
                    }}>Enter details manually</button>
                  )}
                  <button onClick={clearPhoto}>Remove photo</button>
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                {/* Option 1: Photo with AI Analysis */}
                <div
                  onDrop={(event) => handleDrop(event, true)}
                  onDragOver={event => event.preventDefault()}
                  onClick={() => fileInputRef.current?.click()}
                  className="border-2 border-dashed border-amber-500/50 rounded-xl p-6 text-center hover:border-amber-500 hover:bg-amber-500/5 transition-all cursor-pointer"
                >
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept="image/*"
                    capture="environment"
                    onChange={event => handleFileSelect(event, true)}
                    className="hidden"
                  />
                  <div className="text-4xl mb-3">✨📸</div>
                  <h3 className="text-lg font-bold text-amber-400 mb-1">Photo + AI Analysis</h3>
                  <p className="text-gray-400 text-sm">
                    AI will extract bottle details automatically
                  </p>
                </div>

                {/* Divider */}
                <div className="flex items-center gap-3">
                  <div className="flex-1 h-px bg-gray-700" />
                  <span className="text-gray-500 text-xs">or</span>
                  <div className="flex-1 h-px bg-gray-700" />
                </div>

                {/* Option 2: Photo without AI */}
                <div
                  onDrop={event => handleDrop(event, false)}
                  onDragOver={event => event.preventDefault()}
                  onClick={() => fileInputNoAiRef.current?.click()}
                  className="border-2 border-dashed border-blue-500/30 rounded-xl p-4 text-center hover:border-blue-500/50 hover:bg-blue-500/5 transition-all cursor-pointer"
                >
                  <input
                    ref={fileInputNoAiRef}
                    type="file"
                    accept="image/*"
                    capture="environment"
                    onChange={event => handleFileSelect(event, false)}
                    className="hidden"
                  />
                  <div className="flex items-center justify-center gap-3">
                    <span className="text-2xl">📸</span>
                    <div className="text-left">
                      <h3 className="text-sm font-medium text-blue-400">Photo Only (Skip AI)</h3>
                      <p className="text-gray-500 text-xs">Enter details manually</p>
                    </div>
                  </div>
                </div>
              </div>
            )}

            {/* Navigation */}
            <div className="flex justify-between">
              <ActionButton
                onClick={() => goToStep("scan")}
                variant="cancel"
              >
                ← Back
              </ActionButton>
              <ActionButton
                onClick={() => goToStep("review")}
                variant="confirm"
              >
                Next: Review →
              </ActionButton>
            </div>
          </div>
        );

      case "review":
        return (
          <div className="space-y-4">
            {/* Image and Barcode Preview Card */}
            {!isEditMode && (
              <div className="bg-gray-800/50 rounded-xl p-4 border border-gray-700">
                <div className="flex gap-4">
                  {/* Bottle Image */}
                  <div 
                    onClick={() => goToStep("photo")}
                    className="cursor-pointer group"
                  >
                    {imagePreview ? (
                      <div className="relative">
                        <img
                          src={imagePreview}
                          alt="Bottle"
                          className={`w-24 h-24 object-cover rounded-lg border-2 transition-colors ${
                            importResult?.success 
                              ? "border-emerald-500/30 group-hover:border-emerald-500"
                              : aiAnalysisSkipped
                                ? "border-blue-500/30 group-hover:border-blue-500"
                                : "border-amber-500/30 group-hover:border-amber-500"
                          }`}
                        />
                        <div className="absolute inset-0 bg-black/0 group-hover:bg-black/20 rounded-lg transition-colors flex items-center justify-center">
                          <span className="opacity-0 group-hover:opacity-100 text-white text-xs">Change</span>
                        </div>
                        {/* AI status badge */}
                        {aiAnalysisSkipped && (
                          <div className="absolute -top-1 -right-1 bg-blue-500 text-white text-[8px] px-1.5 py-0.5 rounded-full font-medium">
                            Manual
                          </div>
                        )}
                      </div>
                    ) : (
                      <div className="w-24 h-24 rounded-lg border-2 border-dashed border-gray-500 text-gray-300 text-xs text-center flex items-center justify-center">
                        {photoOptional ? "Add optional photo" : "Add bottle photo"}
                      </div>
                    )}
                  </div>

                  {/* Barcode Info */}
                  <div 
                    onClick={() => goToStep("scan")}
                    className="flex-1 cursor-pointer group"
                  >
                    {scannedBarcode ? (
                      <div className="h-full flex flex-col justify-center">
                        <div className="flex items-center gap-2 mb-1">
                          <svg className="w-4 h-4 text-emerald-400" fill="currentColor" viewBox="0 0 24 24">
                            <path d="M2 4h2v16H2V4zm4 0h1v16H6V4zm3 0h2v16H9V4zm4 0h1v16h-1V4zm3 0h2v16h-2V4zm4 0h2v16h-2V4z"/>
                          </svg>
                          <span className="text-emerald-400 text-sm font-medium">{lookup?.kind === "content" ? "QR content · excluded from product lookup" : "Code read"}</span>
                        </div>
                        <code className="break-all text-amber-400 font-mono text-lg group-hover:text-amber-300 transition-colors">
                          {scannedBarcode}
                        </code>
                        {barcodeFound && (
                          <span className="text-emerald-400/70 text-xs mt-1">Found in registry</span>
                        )}
                      </div>
                    ) : barcodeSkipped ? (
                      <div className="h-full flex flex-col justify-center">
                        <div className="flex items-center gap-2 mb-1">
                          <svg className="w-4 h-4 text-gray-500" fill="currentColor" viewBox="0 0 24 24">
                            <path d="M2 4h2v16H2V4zm4 0h1v16H6V4zm3 0h2v16H9V4zm4 0h1v16h-1V4zm3 0h2v16h-2V4zm4 0h2v16h-2V4z" opacity="0.4"/>
                          </svg>
                          <span className="text-gray-500 text-sm font-medium">No Barcode</span>
                        </div>
                        <p className="text-gray-500 text-sm group-hover:text-gray-400 transition-colors">
                          Skipped - tap to add
                        </p>
                      </div>
                    ) : (
                      <div className="h-full flex flex-col justify-center">
                        <div className="flex items-center gap-2 mb-1">
                          <svg className="w-4 h-4 text-red-400" fill="currentColor" viewBox="0 0 24 24">
                            <path d="M2 4h2v16H2V4zm4 0h1v16H6V4zm3 0h2v16H9V4zm4 0h1v16h-1V4zm3 0h2v16h-2V4zm4 0h2v16h-2V4z" opacity="0.4"/>
                          </svg>
                          <span className="text-red-400 text-sm font-medium">No Barcode</span>
                        </div>
                        <p className="text-red-400/70 text-sm group-hover:text-red-400 transition-colors">
                          Tap to scan or skip
                        </p>
                      </div>
                    )}
                  </div>
                </div>

                {/* Status indicators */}
                <div className="flex gap-2 mt-3 pt-3 border-t border-gray-700">
                  <span className="text-xs text-gray-300">
                    {photo?.stored ? "Photo saved" : photo ? "Photo pending" : photoOptional ? "Photo optional" : "Photo required"}
                  </span>
                  <div className={`flex items-center gap-1.5 text-xs px-2 py-1 rounded-full ${
                    scannedBarcode 
                      ? "bg-emerald-900/30 text-emerald-400" 
                      : barcodeSkipped 
                        ? "bg-gray-700 text-gray-400"
                        : "bg-yellow-900/30 text-yellow-400"
                  }`}>
                    <span>{scannedBarcode ? "✓" : barcodeSkipped ? "—" : "?"}</span>
                    <span>{scannedBarcode ? "Barcode" : barcodeSkipped ? "No barcode" : "Barcode needed"}</span>
                  </div>
                </div>
              </div>
            )}

            {/* Form Fields */}
            <div className="space-y-3">
              <div>
                <label className="text-gray-400 text-sm mb-1 block">Name *</label>
                <input
                  type="text"
                  value={name}
                  onChange={e => editFields({ name: e.target.value })}
                  placeholder="Enter Bottle Name"
                  maxLength={64}
                  className="input-amber"
                />
              </div>
              <div>
                <label className="text-gray-400 text-sm mb-1 block">Brand</label>
                <input
                  type="text"
                  value={brand}
                  onChange={e => editFields({ brand: e.target.value })}
                  placeholder="Enter Brand"
                  className="input-amber"
                />
              </div>
              <div>
                <label className="text-gray-400 text-sm mb-1 block">Flavor Profile</label>
                <input
                  type="text"
                  value={flavorProfile}
                  onChange={e => editFields({ flavorProfile: e.target.value })}
                  placeholder="Enter Flavor Profile"
                  className="input-amber"
                />
              </div>
              <div>
                <label className="text-gray-400 text-sm mb-1 block">Spirit Type *</label>
                <SpiritTypeSelect
                  selectedSpiritType={spiritType}
                  onSpiritTypeChange={value => editFields({ spiritType: value })}
                />
              </div>
              <div>
                <label className="text-gray-400 text-sm mb-1 block">Capacity (ml) *</label>
                <input
                  type="number"
                  value={capacity}
                  onChange={e => editFields({ capacity: e.target.value ? Number(e.target.value) : "" })}
                  placeholder="Enter Capacity (ml)"
                  className="input-amber"
                />
              </div>
            </div>

            {canShare && (
              <label className="flex items-start gap-2 text-sm text-gray-300">
                <input type="checkbox" checked={shareProduct} onChange={event => setShareProduct(event.target.checked)} />
                Share these product details with the barcode catalog for other users.
              </label>
            )}

            {/* Action Buttons */}
            <div className="flex gap-3 mt-6">
              {!isEditMode && (
                <ActionButton
                  onClick={() => goToStep("photo")}
                  variant="cancel"
                >
                  ← Back
                </ActionButton>
              )}
              <ActionButton onClick={handleSubmit} disabled={isSaving || busyPhoto || lookupPending} variant="confirm" size="lg">
                {isEditMode ? "Update Bottle" : "Save Bottle"}
              </ActionButton>
              {isEditMode && onEditComplete && (
                <ActionButton onClick={onEditComplete} variant="cancel" size="lg">
                  Cancel
                </ActionButton>
              )}
            </div>

            {/* Start over link */}
            {!isEditMode && (
              <button
                onClick={resetFlow}
                className="w-full text-center text-gray-500 hover:text-gray-400 text-sm mt-2"
              >
                Start over
              </button>
            )}
          </div>
        );

      default:
        return null;
    }
  };

  return (
    <div className="flex flex-col items-center">
      <PageHeader title={isEditMode ? "Edit Bottle" : "Add New Bottle"} />

      <fieldset disabled={isSaving} className="min-w-0 w-full">
        {renderStepSlider()}
        <div className="w-full">{renderStepContent()}</div>
      </fieldset>

      {/* Barcode Scanner Modal */}
      {showScanner && (
        <BarcodeScanner
          onScan={handleBarcodeScan}
          onError={handleScannerError}
          onClose={handleScannerClose}
        />
      )}
    </div>
  );
};

export default AddBottleForm;
