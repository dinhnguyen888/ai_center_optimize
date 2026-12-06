/** @odoo-module **/

/**
 * Native OdooBot messages persist through mail; SSE carries temporary AI progress.
 * Jobs are admitted by a server-owned outbox after the user message commits.
 * This service can watch multiple owned requests without resubmitting messages.
 */
import { reactive } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { rpc } from "@web/core/network/rpc";
import { _t } from "@web/core/l10n/translation";

registry.category("services").add("ai_stream", {
    dependencies: ["mail.store", "notification"],
    start(env, { "mail.store": store, notification }) {
        const state = reactive({ jobs: {} });
        const sources = new Map();
        const watching = new Map();
        const rescan = new Set();
        const phases = {
            decision: _t("Choosing the next action…"),
            codex: _t("Codex is processing…"),
            ocr: _t("Reading the document…"),
            knowledge_search: _t("Searching permitted documents…"),
            regex_extract: _t("Extracting fields…"),
            odoo_read: _t("Reading Odoo data…"),
            odoo_create_draft: _t("Creating a draft…"),
            odoo_update_draft: _t("Updating a draft…"),
        };
        function close(id) {
            sources.get(id)?.close();
            sources.delete(id);
        }
        async function refresh(id) {
            const job = state.jobs[id];
            if (!job) { return; }
            close(id);
            job.error = "";
            try {
                const value = await rpc(`/ai_intergration/chat/${id}/status`, {});
                job.state = value.state;
                if (value.state === "pending_dispatch") {
                    job.phase = _t("Preparing the document…");
                    setTimeout(() => { void refresh(id); }, 1000);
                } else if (["queued", "running"].includes(value.state)) {
                    job.text = "";
                    connect(job);
                } else {
                    const thread = store.Thread.get({ model: "discuss.channel", id: job.channel_id });
                    if (thread) {
                        const messages = await thread.fetchMessages({ after: thread.newestPersistentMessage?.id });
                        for (const message of messages || []) { thread.messages.add(message); }
                    }
                    delete state.jobs[id];
                }
            } catch (error) {
                job.state = "disconnected";
                job.phase = _t("Connection interrupted");
                job.error = _t("Could not retrieve the AI result. Refresh to retry the existing request.");
            }
        }
        function connect(job) {
            close(job.id);
            const source = new EventSource(`/ai_intergration/chat/${job.id}/events`);
            sources.set(job.id, source);
            source.addEventListener("state", (event) => {
                job.state = JSON.parse(event.data).state;
                job.phase = job.state === "queued" ? _t("Waiting for an available worker…") : _t("Processing…");
            });
            source.addEventListener("progress", (event) => {
                const value = JSON.parse(event.data);
                job.phase = phases[value.action || value.tool] || _t("Processing…");
            });
            source.addEventListener("answer_reset", () => { job.text = ""; });
            source.addEventListener("answer_delta", (event) => { job.text += JSON.parse(event.data).text; });
            source.addEventListener("completed", () => { void refresh(job.id); });
            source.addEventListener("failed", () => {
                close(job.id);
                job.state = 'disconnected';
                job.error = _t("The stream is unavailable. Refresh to check the existing request.");
            });
            source.onerror = () => {
                if (sources.get(job.id) !== source) { return; }
                close(job.id);
                job.state = "disconnected";
                job.phase = _t("Connection interrupted");
                job.error = _t("Streaming stopped. Refresh to retrieve the existing request.");
            };
        }
        async function watch(channelId) {
            if (watching.has(channelId)) { rescan.add(channelId); return watching.get(channelId); }
            const work = (async () => {
                try {
                    do {
                    rescan.delete(channelId);
                    const rows = await rpc("/ai_intergration/chat/history", { channel_id: channelId });
                    for (const row of rows) {
                        if (!row.source_message_id || !["pending_dispatch", "queued", "running"].includes(row.state) || state.jobs[row.id]) { continue; }
                        state.jobs[row.id] = { ...row, channel_id: channelId, text: "", error: "", phase: _t("Submitting request…") };
                        await refresh(row.id);
                    }
                    } while (rescan.has(channelId));
                } catch (error) {
                    notification.add(_t("AI is unavailable. Your message is saved; reopen OdooBot to retry."), { type: "warning" });
                }
            })();
            watching.set(channelId, work);
            try { await work; } finally { watching.delete(channelId); }
        }
        return { state, watch, refresh };
    },
});
