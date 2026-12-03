import { onScopeDispose, ref, watch } from "vue";
import { coreApi } from "../services/coreApi.js";
import { approvedTemplates } from "../services/campaignProgress.js";

// Every approved template of a WhatsApp number, across Hub pages, as the campaign form lists them.
// `scope` returns the number's channel, "default" for the site default number, or "" when no template is wanted.
// `templateId` moves to the first template when the chosen one is not in the new list.
export function useApprovedTemplates(scope, templateId, api = coreApi) {
  const templates = ref([]), busy = ref(false), error = ref("");
  let generation = 0, request;
  async function fetchTemplates(channel) {
    const current = ++generation;
    busy.value = true; error.value = "";
    try {
      const rows = await approvedTemplates(after => api("whatsapp.execute", {
        operation: "templates.list", arguments: after ? {after} : {}, ...(channel ? {channel} : {}),
      }, true));
      if (current !== generation) return;
      templates.value = rows;
      if (!rows.some(row => row.id === templateId.value)) templateId.value = rows[0]?.id || "";
    } catch (e) { if (current === generation) error.value = e.message; }
    finally { if (current === generation) busy.value = false; }
  }
  function load() {
    if (busy.value) return request;
    const value = scope();
    request = fetchTemplates(value === "default" ? "" : value);
    return request;
  }
  watch(scope, value => {
    ++generation; busy.value = false; error.value = "";
    templates.value = [];
    if (value) load();
  }, {immediate: true, flush: "sync"});
  onScopeDispose(() => { ++generation; });
  return { templates, busy, error, load };
}
