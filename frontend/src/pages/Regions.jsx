import { useEffect, useState } from "react";
import { notify } from "../lib/notify";
import { Globe, MapPin, Plus, Check, X, Clock, Send } from "lucide-react";
import { useAuth } from "../context/AuthContext";
import {
  getRegions,
  createRegion,
  getRegionRequests,
  createRegionRequest,
  approveRegionRequest,
  rejectRegionRequest,
} from "../api/auth";
import { getErrorMessage } from "@/api/errors";
import ConfirmDialog from "../components/ConfirmDialog";
import InfoTip from "../components/InfoTip";
import { PageLoader, ButtonLoader } from "../components/AppLoader";

const STATUS_LABEL = {
  pending: "Pending",
  approved: "Approved",
  rejected: "Rejected",
};

export default function Regions() {
  const { isSuperuser } = useAuth();
  const [regions, setRegions] = useState([]);
  const [requests, setRequests] = useState([]);
  const [loading, setLoading] = useState(true);

  const [regionName, setRegionName] = useState("");
  const [creatingRegion, setCreatingRegion] = useState(false);

  const [requestName, setRequestName] = useState("");
  const [requestReason, setRequestReason] = useState("");
  const [sendingRequest, setSendingRequest] = useState(false);
  const [busyRequestId, setBusyRequestId] = useState(null);
  const [reviewTarget, setReviewTarget] = useState(null);

  const refresh = async () => {
    try {
      const [regionsRes, requestsRes] = await Promise.all([
        getRegions(),
        getRegionRequests(),
      ]);
      setRegions(regionsRes.data || []);
      setRequests(requestsRes.data || []);
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to load regions"));
    }
  };

  useEffect(() => {
    let ignore = false;

    const load = async () => {
      try {
        const [regionsRes, requestsRes] = await Promise.all([
          getRegions(),
          getRegionRequests(),
        ]);
        if (!ignore) {
          setRegions(regionsRes.data || []);
          setRequests(requestsRes.data || []);
        }
      } catch (error) {
        if (!ignore) {
          notify.error(getErrorMessage(error, "Failed to load regions"));
        }
      } finally {
        if (!ignore) setLoading(false);
      }
    };

    load();
    return () => {
      ignore = true;
    };
  }, []);

  const handleCreateRegion = async () => {
    if (creatingRegion) return;
    const name = regionName.trim();
    if (name.length < 2) {
      notify.error("Region name must be at least 2 characters");
      return;
    }
    setCreatingRegion(true);
    try {
      await createRegion(name);
      notify.success(`Region "${name}" created`);
      setRegionName("");
      await refresh();
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to create region"));
    } finally {
      setCreatingRegion(false);
    }
  };

  const handleRequestRegion = async () => {
    if (sendingRequest) return;
    const name = requestName.trim();
    if (name.length < 2) {
      notify.error("Region name must be at least 2 characters");
      return;
    }
    setSendingRequest(true);
    try {
      await createRegionRequest(name, requestReason.trim());
      notify.success("Request sent to a superuser");
      setRequestName("");
      setRequestReason("");
      await refresh();
    } catch (error) {
      notify.error(getErrorMessage(error, "Failed to send region request"));
    } finally {
      setSendingRequest(false);
    }
  };

  const confirmReview = async () => {
    if (!reviewTarget) return;
    const { action, request } = reviewTarget;
    setBusyRequestId(request.id);
    try {
      if (action === "approve") {
        await approveRegionRequest(request.id);
        notify.success(`Region "${request.name}" created`);
      } else {
        await rejectRegionRequest(request.id);
        notify.success(`Request for "${request.name}" rejected`);
      }
      setReviewTarget(null);
      await refresh();
    } catch (error) {
      notify.error(
        getErrorMessage(
          error,
          action === "approve" ? "Failed to approve request" : "Failed to reject request"
        )
      );
    } finally {
      setBusyRequestId(null);
    }
  };

  if (loading) {
    return (
      <div className="page-content">
        <PageLoader label="Loading regions..." />
      </div>
    );
  }

  const pendingRequests = requests.filter((r) => r.status === "pending");
  const reviewedRequests = requests.filter((r) => r.status !== "pending");

  return (
    <div className="page-content regions-page">
      <div className="regions-page-header">
        <div className="regions-page-title">
          <span className="regions-page-icon">
            <Globe size={22} />
          </span>
          <div>
            <div className="title-with-info">
              <h1>Regions</h1>
              <InfoTip
                title="About regions"
                text={isSuperuser
                  ? "Create regions and review requests from users. Regions group people for regional visibility."
                  : "See all regions. Ask a superuser to create a new region."}
                sections={[
                  ["Available regions:", "Every region in the workspace. Members pick their regions on the Visibility page."],
                  ["Create a new region:", "Superusers create a region directly."],
                  ["Request a new region:", "Members send a request. A superuser approves or rejects it. One request per region can be pending at a time."],
                ]}
              />
            </div>
            <p className="visibility-subtitle">
              {isSuperuser
                ? "Create new regions and review requests from users."
                : "See all regions. Ask a superuser to create a new region."}
            </p>
          </div>
        </div>
      </div>

      {/* Existing regions */}
      <div className="profile-section">
        <div className="section-heading-row">
          <h2>Available regions</h2>
          <span className="section-count-pill">
            {regions.length} region{regions.length === 1 ? "" : "s"}
          </span>
        </div>
        {regions.length === 0 ? (
          <p className="profile-empty">No regions yet.</p>
        ) : (
          <div className="region-manage-grid nice-scroll">
            {regions.map((region) => (
              <div key={region.id} className="region-manage-chip">
                <MapPin size={15} />
                <span>{region.name}</span>
              </div>
            ))}
          </div>
        )}
      </div>

      {isSuperuser ? (
        <>
          {/* Superuser: create region directly */}
          <div className="profile-section">
            <h2>Create a new region</h2>
            <div className="admin-form-card">
              <div className="admin-field">
                <label className="admin-field-label" htmlFor="new-region-name">
                  Region name
                </label>
                <div className="admin-inline-create">
                  <input
                    id="new-region-name"
                    type="text"
                    className="admin-input"
                    placeholder="Region name (for example: Bengaluru)"
                    value={regionName}
                    onChange={(e) => setRegionName(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleCreateRegion()}
                    disabled={creatingRegion}
                  />
                  <button
                    type="button"
                    className="modal-btn-primary admin-create-btn"
                    onClick={handleCreateRegion}
                    disabled={creatingRegion}
                  >
                    {creatingRegion ? <ButtonLoader /> : <Plus size={15} />}
                    {creatingRegion ? "Creating..." : "Create"}
                  </button>
                </div>
              </div>
            </div>
          </div>

          {/* Superuser: pending requests */}
          <div className="profile-section">
            <div className="section-heading-row">
              <h2>Pending requests</h2>
              <span className="section-count-pill">{pendingRequests.length} pending</span>
            </div>
            {pendingRequests.length === 0 ? (
              <p className="profile-empty">No pending requests.</p>
            ) : (
              <div className="region-request-list">
                {pendingRequests.map((request) => (
                  <div key={request.id} className="region-request-card">
                    <div className="region-request-body">
                      <div className="region-request-title">
                        <span>{request.name}</span>
                        <span className="region-status-badge status-pending">
                          <Clock size={12} />
                          {STATUS_LABEL[request.status]}
                        </span>
                      </div>
                      {request.reason && (
                        <p className="region-request-reason">{request.reason}</p>
                      )}
                      <span className="region-request-meta">
                        Requested by {request.requested_by_username}
                      </span>
                    </div>
                    <div className="region-request-actions">
                      <button
                        type="button"
                        className="region-action-btn approve"
                        onClick={() => setReviewTarget({ action: "approve", request })}
                        disabled={busyRequestId === request.id}
                      >
                        <Check size={14} />
                        Approve
                      </button>
                      <button
                        type="button"
                        className="region-action-btn reject"
                        onClick={() => setReviewTarget({ action: "reject", request })}
                        disabled={busyRequestId === request.id}
                      >
                        <X size={14} />
                        Reject
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          {reviewedRequests.length > 0 && (
            <div className="profile-section">
              <h2>Request history</h2>
              <div className="region-request-list">
                {reviewedRequests.map((request) => (
                  <div key={request.id} className="region-request-card">
                    <div className="region-request-body">
                      <div className="region-request-title">
                        <span>{request.name}</span>
                        <span className={`region-status-badge status-${request.status}`}>
                          {STATUS_LABEL[request.status] || request.status}
                        </span>
                      </div>
                      {request.reason && (
                        <p className="region-request-reason">{request.reason}</p>
                      )}
                      <span className="region-request-meta">
                        Requested by {request.requested_by_username}
                        {request.reviewed_by_username
                          ? ` · Reviewed by ${request.reviewed_by_username}`
                          : ""}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </>
      ) : (
        <>
          {/* Normal user: ask a superuser */}
          <div className="profile-section">
            <h2>Request a new region</h2>
            <div className="admin-form-card">
              <div className="admin-field">
                <label className="admin-field-label" htmlFor="request-region-name">
                  Region name
                </label>
                <div className="admin-inline-create">
                  <input
                    id="request-region-name"
                    type="text"
                    className="admin-input"
                    placeholder="Region name (for example: Bengaluru)"
                    value={requestName}
                    onChange={(e) => setRequestName(e.target.value)}
                    disabled={sendingRequest}
                  />
                  <button
                    type="button"
                    className="modal-btn-primary admin-create-btn"
                    onClick={handleRequestRegion}
                    disabled={sendingRequest}
                  >
                    {sendingRequest ? <ButtonLoader /> : <Send size={15} />}
                    {sendingRequest ? "Sending..." : "Send"}
                  </button>
                </div>
              </div>
              <div className="admin-field">
                <label className="admin-field-label" htmlFor="request-region-reason">
                  Reason (optional)
                </label>
                <textarea
                  id="request-region-reason"
                  className="admin-input region-request-textarea"
                  rows={3}
                  placeholder="Why do you need this region?"
                  value={requestReason}
                  onChange={(e) => setRequestReason(e.target.value)}
                />
              </div>
            </div>
          </div>

          <div className="profile-section">
            <h2>My requests</h2>
            {requests.length === 0 ? (
              <p className="profile-empty">You have not sent any region requests yet.</p>
            ) : (
              <div className="region-request-list">
                {requests.map((request) => (
                  <div key={request.id} className="region-request-card">
                    <div className="region-request-body">
                      <div className="region-request-title">
                        <span>{request.name}</span>
                        <span className={`region-status-badge status-${request.status}`}>
                          {STATUS_LABEL[request.status] || request.status}
                        </span>
                      </div>
                      {request.reason && (
                        <p className="region-request-reason">{request.reason}</p>
                      )}
                      {request.review_note && (
                        <p className="region-request-reason">
                          Note: {request.review_note}
                        </p>
                      )}
                      <span className="region-request-meta">
                        Sent {new Date(request.created_at).toLocaleString()}
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </>
      )}

      <ConfirmDialog
        open={Boolean(reviewTarget)}
        title="Review region request"
        message={
          reviewTarget
            ? reviewTarget.action === "approve"
              ? `Create region "${reviewTarget.request.name}" and approve this request?`
              : `Reject the request for "${reviewTarget.request.name}"?`
            : ""
        }
        confirmLabel={reviewTarget?.action === "approve" ? "Approve" : "Reject"}
        tone={reviewTarget?.action === "approve" ? "success" : "danger"}
        busy={Boolean(reviewTarget) && busyRequestId === reviewTarget.request.id}
        onConfirm={confirmReview}
        onCancel={() => !busyRequestId && setReviewTarget(null)}
      />
    </div>
  );
}
