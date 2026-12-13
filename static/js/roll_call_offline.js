/**
 * Offline-Resilient & Local Sync Handler for Roll Call Attendance
 * Eden Senior High School Boarding Management System
 */

(function() {
    const explicitUserScope =
        document.body &&
        document.body.dataset &&
        document.body.dataset.userScope;
    const host =
        window.location && window.location.host
            ? window.location.host
            : "test";
    const QUEUE_KEY = explicitUserScope
        ? `eden_roll_call_offline_queue:${host}:${explicitUserScope}`
        : "eden_roll_call_offline_queue";
    const MAX_SERVER_ATTEMPTS = 3;
    const STALE_AFTER_MS = 60 * 60 * 1000;

    function getQueue() {
        try {
            const queue = JSON.parse(localStorage.getItem(QUEUE_KEY) || "[]");
            return Array.isArray(queue) ? queue : [];
        } catch (e) {
            return [];
        }
    }

    function showQueueError(message) {
        document.body.dispatchEvent(new CustomEvent("showToast", {
            detail: { level: "error", message },
            bubbles: true,
        }));
    }

    function saveQueue(queue) {
        try {
            localStorage.setItem(QUEUE_KEY, JSON.stringify(queue));
            updateSyncIndicator();
            return true;
        } catch (e) {
            console.error("Failed to save to localStorage:", e);
            showQueueError(
                "Attendance marks could not be saved offline. Keep this page open and retry."
            );
            return false;
        }
    }

    function createOperationKey(previous) {
        return previous && previous.idempotencyKey
            ? previous.idempotencyKey
            : (typeof crypto !== "undefined" && crypto.randomUUID
                ? crypto.randomUUID()
                : `offline-${Date.now()}-${Math.random().toString(36).slice(2)}`);
    }

    function createChangedPayloadOperationKey(previous) {
        const candidate = typeof crypto !== "undefined" && crypto.randomUUID
            ? crypto.randomUUID()
            : `offline-${Date.now()}-${Math.random().toString(36).slice(2)}`;
        if (!previous || candidate !== previous.idempotencyKey) return candidate;
        return `offline-${Date.now()}-${Math.random().toString(36).slice(2)}`;
    }

    function enqueueMark(url, status, entryId, remarks = "") {
        const queue = getQueue();
        const index = queue.findIndex(item => item.entryId === entryId);
        const previous = index >= 0 ? queue[index] : null;
        const payloadChanged = previous
            && (previous.status !== status || (previous.remarks || "") !== remarks);
        const mark = {
            url: url,
            status: status,
            remarks: remarks,
            entryId: entryId,
            idempotencyKey: payloadChanged
                ? createChangedPayloadOperationKey(previous)
                : createOperationKey(previous),
            timestamp: Date.now(),
            attempts: previous ? previous.attempts || 0 : 0,
        };
        if (index >= 0) {
            queue[index] = mark;
        } else {
            queue.push(mark);
        }
        return saveQueue(queue);
    }

    function updateSyncIndicator() {
        const queue = getQueue();
        let indicator = document.getElementById("roll-call-offline-sync-indicator");
        
        if (!indicator) {
            const container = document.getElementById("roll-call-roster");
            if (!container) return;
            
            indicator = document.createElement("div");
            indicator.id = "roll-call-offline-sync-indicator";
            indicator.className = "rounded-lg px-3 py-2 text-xs font-semibold flex items-center justify-between gap-2 shadow-xs transition-all";
            container.parentNode.insertBefore(indicator, container);
        }

        if (queue.length === 0) {
            if (indicator.dataset.hadErrors === "true") {
                indicator.className = "rounded-lg px-3 py-2 text-xs font-semibold flex items-center justify-between gap-2 bg-emerald-50 text-emerald-800 border border-emerald-200";
                indicator.innerHTML = `<span>✓ All attendance marks synced to server</span>`;
                setTimeout(() => {
                    if (getQueue().length === 0 && indicator) {
                        indicator.remove();
                    }
                }, 3000);
            } else {
                indicator.remove();
            }
        } else {
            indicator.dataset.hadErrors = "true";
            indicator.className = "rounded-lg px-3 py-2 text-xs font-semibold flex items-center justify-between gap-2 bg-amber-50 text-amber-800 border border-amber-300";
            indicator.innerHTML = `
                <div class="flex items-center gap-2">
                    <span class="w-2 h-2 rounded-full bg-amber-500 animate-pulse"></span>
                    <span>Offline / Poor Signal: <strong>${queue.length}</strong> mark(s) saved locally. Syncing when network returns...</span>
                </div>
                <button type="button" id="force-roll-call-sync-btn" class="px-2 py-0.5 bg-amber-700 hover:bg-amber-800 text-white rounded text-[11px] font-bold">
                    Retry Now
                </button>
            `;
            const retryBtn = document.getElementById("force-roll-call-sync-btn");
            if (retryBtn) {
                retryBtn.onclick = () => flushQueue({ force: true });
            }
        }
    }

    async function flushQueue({ force = false } = {}) {
        const queue = getQueue();
        if (queue.length === 0 || (!force && !navigator.onLine)) return;

        let csrfToken = "";
        const csrfTokenEl = document.querySelector("[name=csrfmiddlewaretoken]") || 
                            document.querySelector("meta[name=csrf-token]");
        if (csrfTokenEl) {
            csrfToken = csrfTokenEl.value || csrfTokenEl.content || "";
        }
        if (!csrfToken && document.cookie) {
            const match = document.cookie.match(/csrftoken=([^;]+)/);
            if (match) csrfToken = decodeURIComponent(match[1]);
        }

        const remaining = [];
        let expiredCount = 0;
        let failedCount = 0;
        for (const item of queue) {
            if (Date.now() - item.timestamp > STALE_AFTER_MS) {
                expiredCount += 1;
                continue;
            }
            try {
                const formData = new FormData();
                formData.append("status", item.status);
                if (item.remarks) formData.append("remarks", item.remarks);
                if (csrfToken) formData.append("csrfmiddlewaretoken", csrfToken);

                const response = await fetch(item.url, {
                    method: "POST",
                    body: formData,
                    headers: {
                        "X-Requested-With": "XMLHttpRequest",
                        "X-CSRFToken": csrfToken,
                        ...(item.idempotencyKey ? { "Idempotency-Key": item.idempotencyKey } : {})
                    }
                });

                if (!response.ok) {
                    if (response.status === 409) {
                        remaining.push(item);
                        failedCount += 1;
                        continue;
                    }
                    if (response.status >= 400 && response.status < 500) {
                        failedCount += 1;
                        continue;
                    }
                    const attempts = (item.attempts || 0) + 1;
                    if (attempts < MAX_SERVER_ATTEMPTS) {
                        remaining.push({ ...item, attempts });
                    } else {
                        failedCount += 1;
                    }
                }
            } catch (err) {
                remaining.push(item);
            }
        }

        if (!saveQueue(remaining)) return;
        if (expiredCount > 0) {
            showQueueError(
                `${expiredCount} stale attendance mark(s) were not synced. Verify the roll-call register.`
            );
        }
        if (failedCount > 0) {
            showQueueError(
                `${failedCount} attendance mark(s) could not be synced after repeated attempts. Verify the roll-call register.`
            );
        }
        if (remaining.length === 0) {
            updateSyncIndicator();
        }
    }

    // Intercept HTMX network failures during roll call. The bundled htmx build
    // raises "htmx:error" when fetch rejects (offline, DNS, timeout) and
    // "htmx:response:error" when the server answers with a 4xx/5xx, so only the
    // first may be re-queued: a rejected response already reached the server.
    document.addEventListener("htmx:error", function(evt) {
        const ctx = evt.detail && evt.detail.ctx;
        const request = ctx && ctx.request;
        const path = (request && request.action) || "";
        if (!path.includes("/operations/roll-call/entry/")) return;

        const body = request.body;
        const status = body && typeof body.get === "function" ? body.get("status") : "";
        const remarks = body && typeof body.get === "function"
            ? (body.get("remarks") || "")
            : "";
        const match = path.match(/\/operations\/roll-call\/entry\/([^/?#]+)/);
        const entryId = match ? match[1] : "";
        const target = ctx.target;

        if (status && entryId) {
            if (!enqueueMark(path, status, entryId, remarks)) return;
            // Optimistic UI updates
            if (target && target.classList) {
                target.classList.remove("bg-rose-50/30", "bg-emerald-50/30", "bg-amber-50/30", "bg-sky-50/30");
                if (status === "Present") target.classList.add("bg-emerald-50/30");
                else if (status === "Absent") target.classList.add("bg-rose-50/30");
                else if (status === "Infirmary") target.classList.add("bg-sky-50/30");
            }
        }
    });

    // Auto-sync listeners
    window.addEventListener("online", flushQueue);
    setInterval(flushQueue, 15000); // Check every 15s

    document.addEventListener("DOMContentLoaded", function() {
        updateSyncIndicator();
        if (getQueue().length > 0) {
            flushQueue();
        }
    });
})();
