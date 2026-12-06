/** @odoo-module **/

/**
 * Extend stock OdooBot chat instead of forking Discuss, Composer or message history.
 * The same Thread component renders progress in Discuss and floating chat windows.
 */
import { Component, onMounted, useEffect, useState } from "@odoo/owl";
import { Thread } from "@mail/core/common/thread";
import { Thread as ThreadModel } from "@mail/core/common/thread_model";
import { patch } from "@web/core/utils/patch";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";

class AIProgress extends Component {
    static template = "ai_chatbot.Progress";
    static props = ["thread"];
    setup() {
        this.ai = useService("ai_stream");
        this.state = useState(this.ai.state);
        useEffect(() => { void this.ai.watch(this.props.thread.id); }, () => [this.props.thread.id]);
    }
    get jobs() {
        return Object.values(this.state.jobs).filter((job) => job.channel_id === this.props.thread.id);
    }
}

patch(Thread, { components: { ...Thread.components, AIProgress } });
patch(ThreadModel.prototype, {
    async post(body, postData = {}, extraData = {}) {
        if (this.isCorrespondentOdooBot) {
            const controller = this.store.env.services.action.currentController;
            const id = controller?.currentState?.resId;
            if (controller?.props?.resModel === "sale.order" && Number.isInteger(id) && id > 0) {
                extraData = { ...extraData, context: { ...extraData.context, ai_sale_order_id: id } };
            }
        }
        const message = await super.post(body, postData, extraData);
        if (message && this.isCorrespondentOdooBot) {
            void this.store.env.services.ai_stream.watch(this.id);
        }
        return message;
    },
});

class OpenOdooBot extends Component {
    static template = "ai_chatbot.Open";
    static props = ["*"];
    setup() {
        const orm = useService("orm");
        const action = useService("action");
        onMounted(async () => {
            const id = await orm.call("discuss.channel", "get_ai_chat", []);
            await action.doAction("mail.action_discuss", {
                additionalContext: { active_id: `discuss.channel_${id}` },
            });
        });
    }
}
registry.category("actions").add("ai_chatbot.action_chat", OpenOdooBot);
