import { useEffect, useRef, useState } from "react";
import { approveTrip, createTrip } from "../api.js";
import { useAuth } from "./AuthProvider.jsx";

const EMPTY = { status: "idle", tripId: null, message: "", error: "" };
const DEMO_SAVE_NOTICE = "Create a free account to save plans. This is a public preview: use any email address.";
const DEMO_SAVED_MESSAGE = "Plan saved.";

export default function SavePlanActions({ request, result, formChanged = false }) {
  const { user, openSignIn } = useAuth();
  const [save, setSave] = useState(EMPTY);
  const operation = useRef(0);
  const busy = save.status === "saving" || save.status === "approving";
  const isDemo = result?.demo === true;

  useEffect(() => {
    operation.current += 1;
    setSave(EMPTY);
  }, [request, result]);

  useEffect(() => () => {
    operation.current += 1;
  }, []);

  useEffect(() => {
    if (!formChanged) return;
    operation.current += 1;
    setSave(EMPTY);
  }, [formChanged]);

  async function approveExisting(tripId, operationId) {
    setSave({ status: "approving", tripId, message: "Approving your trip…", error: "" });
    const approved = await approveTrip(tripId);
    if (operation.current !== operationId) return;
    if (!approved.ok) {
      setSave({ status: "error", tripId, message: "", error: approved.message || "Your trip could not be approved. Please retry." });
      return;
    }
    setSave({
      status: "saved",
      tripId,
      message: isDemo ? DEMO_SAVED_MESSAGE : "Your trip was approved and saved.",
      error: "",
    });
  }

  async function savePlan(authenticatedUser = user) {
    if (!authenticatedUser) {
      openSignIn((signedInUser) => savePlan(signedInUser), isDemo ? DEMO_SAVE_NOTICE : "");
      return;
    }
    if (busy || formChanged) return;
    const operationId = ++operation.current;
    if (save.tripId) {
      await approveExisting(save.tripId, operationId);
      return;
    }
    setSave({ status: "saving", tripId: null, message: "Saving your plan…", error: "" });
    const created = await createTrip(request, result);
    if (operation.current !== operationId) return;
    if (!created.ok || !created.data?.id) {
      setSave({ status: "error", tripId: null, message: "", error: created.message || "Your trip could not be saved. Please retry." });
      return;
    }
    await approveExisting(created.data.id, operationId);
  }

  if (!result?.draft) return null;

  const disabled = busy || formChanged;
  if (save.status === "saved" || save.status === "discarded") {
    return (
      <div className="text-small">
        <p role="status" className="text-success">
          {save.message}{save.status === "saved" ? " " : null}
          {save.status === "saved" && (
            <a className="text-primary underline underline-offset-2" href="#/trips">
              {isDemo ? "Open My trips." : "View My trips"}
            </a>
          )}
        </p>
        {save.status === "saved" && isDemo && (
          <p className="mt-2 text-text-muted">Saved plans in this public preview are stored temporarily and may be reset.</p>
        )}
      </div>
    );
  }

  const hasStatus = Boolean(save.message || save.error || formChanged);
  return (
    <section aria-label="Save your plan" className="flex flex-col gap-3 sm:flex-row sm:items-center">
      {hasStatus && (
        <div className="sm:basis-full space-y-2">
          {save.message && <p role="status" className="text-small text-text-muted">{save.message}</p>}
          {save.error && <p role="alert" className="text-small text-danger">{save.error}</p>}
          {formChanged && <p className="text-small text-warning">Update the plan before saving these form changes.</p>}
        </div>
      )}
      <button
        type="button"
        disabled={disabled}
        onClick={() => savePlan()}
        className="inline-flex min-h-11 w-full items-center justify-center rounded-control bg-primary px-4 text-small font-semibold text-on-primary hover:bg-primary-hover disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-text-muted sm:w-auto"
      >
        {busy ? save.message : save.status === "error" ? "Retry" : isDemo ? "Save plan" : "Approve and save"}
      </button>
      {save.status === "idle" && (
        <button
          type="button"
          disabled={disabled}
          onClick={() => setSave({ ...EMPTY, status: "discarded", message: "This plan was discarded." })}
          className="inline-flex min-h-11 w-full items-center justify-center rounded-control border border-border-strong bg-surface px-4 text-small font-semibold text-text hover:bg-surface-muted disabled:cursor-not-allowed disabled:bg-surface-muted disabled:text-text-muted sm:w-auto"
        >
          Discard
        </button>
      )}
    </section>
  );
}
