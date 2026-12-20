<script setup>
import { useLoadMore } from '../composables/useLoadMore'
import { defineAsyncComponent, inject, provide, computed, ref, watch, onBeforeUnmount, onMounted } from "vue";
import { Avatar, Button, Dropdown, ErrorMessage, FeatherIcon } from "@relay/ui";
import { recordTitle } from '../services/recordTitle';
import { linkedTitle } from '../services/linkedTitle';
import { phoneCaption } from '../services/phoneNumber';
import WorkspaceState from "./WorkspaceState.vue";
import UserAvatar from "./UserAvatar.vue";
import InboxDirectory from "./messages/InboxDirectory.vue";
import ConversationTools from "./messages/ConversationTools.vue";
import ContactDetails from "./ContactDetails.vue";
import ChatPanel from "./messages/ChatPanel.vue";
import { canStartChat, channelOffText, noReplyText, plainChatError } from "../services/chatErrors";
import { objectValue } from './messageContent';
import MessageThread from "./messages/MessageThread.vue";
import ThreadSkeleton from "./messages/ThreadSkeleton.vue";
import MessageComposer from "./messages/MessageComposer.vue";
import ComposerMore from "./messages/ComposerMore.vue";
import { composerActions } from "../services/composerActions";
import ContactEndpoints from "./messages/ContactEndpoints.vue";
import { useMessages } from "../composables/useMessages";
import { useThreadNotes } from "../composables/useThreadNotes";
import { useSendNumbers } from "../composables/useSendNumbers";
import { useConversationPresence } from "../composables/useConversationPresence";
import { useRealtimeRefresh } from "../composables/useRealtimeRefresh";
import { coreApi } from "../services/coreApi";
import { messagesKey } from "../composables/messagesContext";
import { useEnabledChannels } from "../composables/useEnabledChannels";
import { channelCan } from "../services/enabledChannels";
import { closeRoute, openRoute } from "../useViewRoute";
import { DOCKED_PANEL_WIDTH, useMobileLayout, useWideScreen } from "../composables/useMobileLayout";
import { contactInfoRoute, isContactInfoRoute } from "../services/mobileNav";
import { linkedLabel, recordIcon } from "../services/contactLinks";
import { useConversationThreads } from "../composables/useConversationThreads";
import { contactThread, newestThread, openingThread, replyLock, rowChannels, sourceThread, threadMatches } from "../services/conversationThreads";
import ThreadTabs from "./messages/ThreadTabs.vue";
import ThreadDetails from "./messages/ThreadDetails.vue";

// Panels and dialogs that open on demand load in their own chunks, so the inbox paints sooner.
const loadContactInfoPage = () => import('./messages/ContactInfoPage.vue')
const loadEmailComposer = () => import('./messages/EmailComposer.vue')
const loadNoteComposer = () => import('./messages/NoteComposer.vue')
const loadChatTickets = () => import('./tickets/ChatTickets.vue')
const StartConversation = defineAsyncComponent(() => import('./messages/StartConversation.vue'))
const ConversationCases = defineAsyncComponent(() => import('./messages/ConversationCases.vue'))
const ConversationTopics = defineAsyncComponent(() => import('./messages/ConversationTopics.vue'))
const ConversationDeliveries = defineAsyncComponent(() => import('./messages/ConversationDeliveries.vue'))
const CreateTicketDialog = defineAsyncComponent(() => import('./messages/CreateTicketDialog.vue'))
const InternalNotes = defineAsyncComponent(() => import('./messages/InternalNotes.vue'))
const MessageSearch = defineAsyncComponent(() => import('./messages/MessageSearch.vue'))
const BusinessMessageSearch = defineAsyncComponent(() => import('./messages/BusinessMessageSearch.vue'))
const ConversationSummary = defineAsyncComponent(() => import('./messages/ConversationSummary.vue'))
const ContactInfoPage = defineAsyncComponent(loadContactInfoPage)
const EmailComposer = defineAsyncComponent(loadEmailComposer)
const NoteComposer = defineAsyncComponent(loadNoteComposer)
const ChatTickets = defineAsyncComponent(loadChatTickets)

let prefetchHandle = null
function scheduleChatChunkPrefetch() {
  if (typeof navigator !== 'undefined' && navigator.connection?.saveData) return
  const runPrefetch = () => {
    prefetchHandle = null
    for (const load of [loadEmailComposer, loadNoteComposer, loadContactInfoPage, loadChatTickets]) {
      Promise.resolve().then(load).catch(() => {})
    }
  }
  if (typeof window !== 'undefined' && typeof window.requestIdleCallback === 'function') {
    prefetchHandle = { idle: true, id: window.requestIdleCallback(runPrefetch, { timeout: 2500 }) }
  } else {
    prefetchHandle = { idle: false, id: setTimeout(runPrefetch, 600) }
  }
}
function cancelChatChunkPrefetch() {
  if (!prefetchHandle) return
  if (prefetchHandle.idle && typeof window !== 'undefined' && typeof window.cancelIdleCallback === 'function') {
    window.cancelIdleCallback(prefetchHandle.id)
  } else {
    clearTimeout(prefetchHandle.id)
  }
  prefetchHandle = null
}

const initialReplyWindow = ref(null);
const initialReaders = ref(null);
let hydratedBusinessScope = "";
function onBusinessOpen(res, { scope } = {}) {
  ++contactRequest;
  hydratedBusinessScope = scope || (businessType.value && businessName.value ? JSON.stringify([businessType.value, businessName.value]) : "");
  linkedContacts.value = Array.isArray(res.contacts) ? res.contacts : (res.contacts?.items || []);
  contactsError.value = "";
  contactsBusy.value = false;
  threads.hydrate(res.threads, res.active_thread);
  if (res.comments !== undefined) threadNotes.hydrate(res.comments, conversationContact.value);
  initialReplyWindow.value = res.reply_window
    ? { ...res.reply_window, _channel: channel.value, _endpoint: state.endpoint.value }
    : null;
  initialReaders.value = res.readers != null
    ? (Array.isArray(res.readers) ? res.readers : (res.readers.readers || []))
    : null;
}
const state = useMessages({ threads: true, onBusinessOpen });
// One tab per thread (a contact endpoint on one of our channels); the reply stays on the open thread.
const threads = useConversationThreads(state);
const channelEnabled = useEnabledChannels();
const capabilities = inject("relayCapabilities", ref({}));
const deliveriesOpen = ref(false), contactRecord = ref(null), contactSeed = ref(null);
const contactProfileCache = new Map();
const PROFILE_CACHE_MAX = 10;
let profileController = null, contactsController = null;
function cacheProfile(contact, record) {
  if (!contact || !record) return;
  contactProfileCache.delete(contact);
  contactProfileCache.set(contact, record);
  while (contactProfileCache.size > PROFILE_CACHE_MAX) contactProfileCache.delete(contactProfileCache.keys().next().value);
}
function optimisticContactRecord(seed) {
  if (!seed || typeof seed !== 'object') return null;
  return {
    display_name: seed.display_name || seed.title || seed.label || seed.contact || '',
    contact: seed.contact || '',
    phone: seed.phone || '',
    email: seed.email || '',
    link_count: seed.unlinked ? 0 : undefined,
    primary: seed.primary || null,
    _optimistic: true,
  };
}
const casesOpen = ref(false), topicsOpen = ref(false);
const activeBusiness = computed(() => ({
  businessDoctype: businessType.value || source.value?.business_doctype || "",
  businessName: businessName.value || source.value?.business_name || "",
}));
// The composer is in "reply" or "note" mode; a note can link one message or answer another note.
const noteBusy = ref(false);
const composeMode = ref('reply'), noteMessages = ref([]), noteReply = ref(null);
const noteContact = computed(() => noteMessages.value[0]?.relay_contact || conversationContact.value);
const ticketMessages = ref([]);
const ticketOpen = ref(false), ticketMessage = ref(null);
// One side panel at a time: "notes", "search" or "contact".
const panel = ref('');
const notesOpen = computed(() => panel.value === 'notes' && !!conversationContact.value);
const searchOpen = computed(() => panel.value === 'search');
const noteBusiness = computed(() => noteMessages.value[0]?.business_name
  ? { businessDoctype: noteMessages.value[0].business_doctype, businessName: noteMessages.value[0].business_name }
  : activeBusiness.value);
const frappeContact = computed(() => source.value?.frappe_contact || contactRecord.value?.contact || '');

provide(messagesKey, state);
const numbers = useSendNumbers(state, capabilities);
// On a site with several WhatsApp numbers the header names the number the customer wrote to.
const wroteTo = computed(() => numbers.active.value ? numbers.wroteTo.value : null);
const {
  businessType, businessName, businessContext, openBusiness,
  newer, restored, loadNewer, loadOlder, paging, pagingError, selected, rows, more, source, emoji,
  busy, error, connectionError, notice, channel, history, reply,
  focusMessage, openQuote, send, run,
} = state;
const conversationContact = computed(() => source.value?.relay_contact || selected.value || '');
const threadNotes = useThreadNotes(conversationContact), replyClosed = ref(false);

const startOpen = ref(false), startTemplate = ref(false), startBusiness = ref(false), startContact = ref(""), startChannel = ref(""), startContactLabel = ref(""), summaryOpen = ref(false);
const linkedContacts = ref([]), contactsBusy = ref(false), contactsError = ref("");
let contactRequest = 0;

const active = computed(() => selected.value || businessName.value);
// A contact without a name is shown by its phone number.
function contactTitle(record) {
  const name = recordTitle(record?.primary || record, '');
  return phoneCaption(name) || name || phoneCaption(record?.display_name) || phoneCaption(record?.contact) || 'Conversation';
}
const title = computed(() => (businessContext.value?.title ? recordTitle(businessContext.value) : '') || (businessName.value ? linkedTitle(businessType.value, businessName.value) : contactTitle(contactRecord.value)));
const groupLabel = computed(() => businessContext.value?.grouping_value || "");
const groupPath = computed(() => {
  const groups = Array.isArray(businessContext.value?.groups) ? businessContext.value.groups.map(g => g?.value).filter(Boolean) : [];
  return groups.length ? groups.join(' › ') : groupLabel.value;
});
const doctypePill = computed(() => businessName.value ? (businessContext.value?.doctype_label || businessType.value) : (primary.value ? (primary.value.doctype_label || primary.value.doctype) : ''));
const optimisticChannels = computed(() => {
  if (threads.items.value.length) return [];
  if (businessName.value) return rowChannels({ threads: businessContext.value?.channels || [] });
  if (selected.value && contactSeed.value) {
    const list = Array.isArray(contactSeed.value.threads) && contactSeed.value.threads.length
      ? contactSeed.value.threads
      : contactSeed.value.channel ? [{ channel: contactSeed.value.channel, provider: contactSeed.value.provider || '' }] : [];
    return rowChannels({ threads: list });
  }
  return [];
});
const openingLoading = computed(() => !source.value && ((!threadOpen.value && !noThreads.value) || busy.value));
// The server reads one thread at a time, so every loaded row belongs to the open thread.
const visibleRows = computed(() => state.displayRows.value);
const latestTicketMessage = computed(() => visibleRows.value.findLast(row => !row._pending && row.name) || source.value || null);
const threadOpen = computed(() => !!channel.value);
const activeThread = computed(() => threads.items.value.find(thread => threadMatches(thread, channel.value, state.endpoint.value))
  || (threadOpen.value && source.value ? sourceThread(source.value) : null));
const activeContact = computed(() => linkedContacts.value.find(item => item.value === activeThread.value?.frappe_contact) || null);
const lock = computed(() => replyLock(activeThread.value));
const noThreads = computed(() => threads.ready.value && !threads.items.value.length && !threadOpen.value);
// The threads read failed: the chat shows only the error and Retry.
const threadsFailed = computed(() => !threadOpen.value && !threads.ready.value && !!threads.error.value && !threads.loading.value);
// The details panel's record: the business chat's record (with groups, profile_fields and panel extensions), else the contact's primary record.
const panelRecord = computed(() => {
  if (!businessName.value) {
    return primary.value ? { ...primary.value, raw_doctype: primary.value.doctype, doctype: primary.value.doctype_label || primary.value.doctype } : null;
  }
  return {
    raw_doctype: businessType.value,
    doctype: businessContext.value?.doctype_label || businessType.value,
    name: businessName.value,
    title: title.value,
    profile: businessContext.value?.profile,
    profile_fields: businessContext.value?.profile_fields,
    groups: businessContext.value?.groups || [],
    panel: businessContext.value?.panel || null,
  };
});
// The chat page sliding in or out moves the inbox list under it; a class on the section does this without a :has() rule, which made every message insert re-check the whole page.
const isMobile = useMobileLayout(), infoOpen = ref(false), linking = ref(false), pageMotion = ref('');
// Only the thread drives the list's push and pop: the empty pane's own enter and leave would overwrite them.
const motion = (element, value) => { if (!element.classList.contains('whatsapp-empty-pane')) pageMotion.value = isMobile.value ? value : '' }
const primary = computed(() => businessName.value ? null : contactRecord.value?.primary);
const otherLinks = computed(() => businessName.value ? '' : linkedLabel(contactRecord.value));
// Overflow menu exposes Notes, Topics, Cases (now reachable on desktop!), AI Summary (when AI enabled), Deliveries, and Search.
const menuActions = computed(() => [
  ...(conversationContact.value ? [
    { label: 'Internal notes', icon: 'message-square', onClick: openNotes },
    { label: 'Topics', icon: 'list', onClick: () => { topicsOpen.value = true; } },
    { label: 'Cases', icon: 'briefcase', onClick: () => { casesOpen.value = true; } },
  ] : []),
  ...(businessName.value && capabilities.value?.ai ? [
    { label: 'AI summary', icon: 'sparkles', onClick: () => { summaryOpen.value = true; } },
  ] : []),
  ...(conversationContact.value ? [
    { label: 'Delivery failures and retry', icon: 'alert-circle', onClick: () => { deliveriesOpen.value = true; } },
  ] : []),
  ...(isMobile.value && latestTicketMessage.value ? [
    { label: 'Create ticket', icon: 'ticket', onClick: () => openTicket(latestTicketMessage.value) },
  ] : []),
  { label: 'Search conversation', icon: 'search', onClick: () => togglePanel('search') },
]);
// A pending send retries through the composer queue; a sent message the provider failed is sent again by the server.
function retryMessage(message) {
  if (message._pending) return state.retryPending(message);
  return run(async () => {
    await coreApi('messaging.retry', { message: message.name }, true);
    showToast('Sent again');
    await history();
  });
}
function togglePanel(name) { panel.value = panel.value === name ? '' : name; }
const provider = computed(() => objectValue(source.value?.provider_context).provider || "");
const channelLine = computed(() => {
  if (!source.value) return "";
  const label = linkedTitle("Relay Channel", source.value.channel, "");
  return [provider.value, label].filter((value, index, list) => value && list.indexOf(value) === index).join(" · ");
});
// Line two of the header names the person: name, phone and email, each once.
const personName = computed(() => { const name = recordTitle(contactRecord.value, ''); return phoneCaption(name) ? '' : name; });
// The chat's own address comes first; the Contact's saved mobile and email fill in the other.
const phone = computed(() => {
  const own = provider.value === 'Telegram' ? phoneCaption(activeThread.value?.endpoint_label) : provider.value === 'Email' ? '' : phoneCaption(source.value?.sender_endpoint);
  const value = own || phoneCaption(contactRecord.value?.display_name) || contactRecord.value?.phone || '';
  return value === title.value ? '' : value;
});
const email = computed(() => {
  const value = (provider.value === 'Email' ? source.value?.sender_endpoint : '') || contactRecord.value?.email || '';
  return value === title.value ? '' : value;
});
const whoName = computed(() => personName.value === title.value ? '' : personName.value);
const channelCaption = computed(() => wroteTo.value ? `Wrote to ${wroteTo.value.label}` : channelLine.value);
const whoLine = computed(() => [whoName.value, phone.value, email.value, channelCaption.value].filter(Boolean).join(' · '));
function readInfoRoute() { infoOpen.value = location.hash.split("?")[0] === "#/messages" && isContactInfoRoute(location.hash); }
function openInfo(link = false) { linking.value = link; openRoute(contactInfoRoute(location.hash)); infoOpen.value = true; }
// Calm 3-pane default: Right Business Record Drawer is CLOSED by default on all viewports,
// opening smoothly on Info button click (docked on wide screens, slide-over with scrim on smaller viewports).
const docked = useWideScreen(DOCKED_PANEL_WIDTH);
const drawerOpen = ref(false);
const contextShown = computed(() => panel.value === 'contact' || (!panel.value && drawerOpen.value && !isMobile.value));
function toggleContext() {
  linking.value = false;
  const next = !contextShown.value;
  drawerOpen.value = next;
  panel.value = next ? 'contact' : '';
}
function closeDetails() { linking.value = false; drawerOpen.value = false; panel.value = ''; }
// "Link record" opens the link form itself, not the full contact details.
function openLinking() {
  if (isMobile.value) { openInfo(true); return; }
  const shown = contextShown.value && linking.value;
  linking.value = !shown;
  drawerOpen.value = !shown;
  panel.value = shown ? '' : 'contact';
}
// Phones open the contact info page; desktop opens the slide-over/docked record drawer.
function toggleInfo() { if (!isMobile.value) toggleContext(); else if (infoOpen.value) closeInfo(); else openInfo(); }
const unlinked = computed(() => !businessName.value && contactRecord.value && !Number(contactRecord.value.link_count));
const canLink = computed(() => Boolean(unlinked.value && capabilities.value?.manage));
function closeInfo() {
  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  params.delete("info");
  closeRoute("#/messages?" + params);
  infoOpen.value = false;
}
function infoAction(open) { closeInfo(); open(); }
// After a link from "Link record" the header shows the record, so the form closes.
function linked() {
  loadProfile(selected.value);
  if (linking.value) { closeDetails(); }
}
function replyTo(message) {
  reply(message);
  const bubble = document.querySelector(`[data-message="${CSS.escape(message.name)}"]`);
  bubble?.classList.add('reply-flash');
  setTimeout(() => bubble?.classList.remove('reply-flash'), 1400);
}

async function loadBusinessContacts() {
  const request = ++contactRequest;
  contactsController?.abort();
  contactsController = null;
  linkedContacts.value = [];
  contactsError.value = "";
  if (!businessType.value || !businessName.value) { contactsBusy.value = false; return; }
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  contactsController = controller;
  contactsBusy.value = true;
  try {
    const result = controller
      ? await coreApi("business_inbox.contacts", { doctype: businessType.value, name: businessName.value }, false, { signal: controller.signal })
      : await coreApi("business_inbox.contacts", { doctype: businessType.value, name: businessName.value });
    if (request !== contactRequest) return;
    linkedContacts.value = result.items || [];
  } catch (e) {
    if (e?.name === 'AbortError' || e?.code === 20) return;
    if (request === contactRequest) contactsError.value = e.message;
  } finally {
    if (contactsController === controller) contactsController = null;
    if (request === contactRequest) contactsBusy.value = false;
  }
}

// The URL names the open thread, so a reload or a shared link opens the same tab.
function threadRoute(thread) {
  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  if (businessName.value) params.delete("contact");
  params.set("thread", thread.key);
  openRoute("#/messages?" + params.toString(), true);
}
function chooseThread(thread) {
  if (!thread) return;
  if (!threadMatches(thread, channel.value, state.endpoint.value)) { initialReplyWindow.value = null; initialReaders.value = null; closeNotes(); closeTicket(); }
  state.openThread(thread);
  threadRoute(thread);
}
// A record opens on the routed thread, else on the thread with the newest unread message, else on the newest thread.
function openFirstThread() {
  if (threadOpen.value || busy.value || !threads.ready.value || !threads.items.value.length) return;
  const params = new URLSearchParams(location.hash.split("?")[1] || "");
  const routedContact = businessName.value ? params.get("contact") : "";
  const thread = (routedContact && contactThread(threads.items.value, routedContact)) || openingThread(threads.items.value, params.get("thread") || "");
  if (thread) state.openThread(thread);
}
watch([threads.ready, threads.items, busy, threadOpen], openFirstThread, { flush: 'post' });
// The inbox "+" starts empty; chat buttons start with the chat's contact and, in a business chat, its record.
function openStart({ contact = "", template = false, business = false } = {}) {
  startTemplate.value = template;
  startBusiness.value = business;
  startContact.value = contact;
  startChannel.value = numbers.active.value && contact && contact === numbers.contact.value ? numbers.current.value : "";
  startContactLabel.value = business ? linkedContacts.value.find(item => item.value === contact)?.label || ""
    : contact ? recordTitle(contactRecord.value, "") || title.value : "";
  startOpen.value = true;
}
function startInChat(template = false) {
  if (!businessName.value) return openStart({ contact: selected.value, template });
  openStart({ contact: source.value?.frappe_contact || "", template, business: true });
}
// A new conversation or inline template adds a message to a thread: refresh history cleanly.
async function started(result) {
  startOpen.value = false;
  if (!startBusiness.value && result?.contact && result.contact !== selected.value && !businessName.value) {
    await openContact(result.contact);
    return;
  }
  await threads.load();
  const thread = newestThread(threads.items.value);
  if (thread && !threadMatches(thread, channel.value, state.endpoint.value)) chooseThread(thread);
  else await run(() => history());
}
async function templateSent() {
  showToast('Template sent');
  await threads.load();
  await run(() => history());
}
function openContact(contact, seedRow = null) {
  if (!contact) return;
  contactSeed.value = seedRow && typeof seedRow === 'object' ? seedRow : null;
  openRoute('#/messages?contact=' + encodeURIComponent(contact), !!active.value);
  return state.open(contact);
}
function openTicket(message) {
  ticketMessages.value = [message].flat().filter(Boolean);
  ticketMessage.value = ticketMessages.value[0] || null;
  ticketOpen.value = !!ticketMessage.value;
}
function closeTicket() { ticketOpen.value = false; ticketMessage.value = null; ticketMessages.value = []; }
function closeNotes() { casesOpen.value = false; topicsOpen.value = false; if (panel.value === 'notes') panel.value = ''; setComposeMode('reply'); }
function openNotes() { if (conversationContact.value) panel.value = 'notes'; }
function setComposeMode(mode) {
  composeMode.value = mode;
  if (mode === 'reply') { noteMessages.value = []; noteReply.value = null; }
}
function startNote(message = null, reply = null) {
  setComposeMode('note');
  noteMessages.value = message ? [message] : [];
  noteReply.value = reply;
  // The phone notes panel covers the chat, so it closes to show the note composer.
  if (isMobile.value && panel.value === 'notes') panel.value = '';
}
const toast = ref(null);
let toastTimer;
function showToast(text, href = '') {
  clearTimeout(toastTimer);
  toast.value = { text, href };
  toastTimer = setTimeout(() => { toast.value = null; }, href ? 5000 : 2500);
}
onBeforeUnmount(() => clearTimeout(toastTimer));
// A switched-off channel cannot send, so the composer shows a banner in place of replies; notes still work.
const channels = ref(null);
coreApi('api.channel_options').then(result => { channels.value = result.items; }, () => {});
const channelOff = computed(() => !!source.value && !!channels.value && !channels.value.some(row => row.name === source.value.channel && row.enabled));
// A reply stays on its thread, so a switched-off channel closes replies even on a site with other numbers.
const replyOff = computed(() => channelOff.value ? channelOffText(provider.value) : '');
const replyContact = computed(() => activeContact.value || (linkedContacts.value.length === 1 ? linkedContacts.value[0] : null));
const noReplyCopy = computed(() => noReplyText({ contact: replyContact.value }));

const lastVisible = ref(""), visibleMessages = ref([]);
const contactRows = computed(() => visibleRows.value.filter(row => row.relay_contact === conversationContact.value && !row._pending));
const { people } = useConversationPresence({
  get contact() { return selected.value; },
  get businessDoctype() { return businessType.value; },
  get businessName() { return businessName.value; },
  get lastVisible() { return lastVisible.value; },
  get visibleMessages() { return visibleMessages.value; },
}, () => {});

// The chat title and record bar show the primary record, so a link change in contact details reloads the profile.
async function loadProfile(contact) {
  profileController?.abort();
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  profileController = controller;
  try {
    const record = controller
      ? await coreApi('api.contact_profile', { contact }, false, { signal: controller.signal })
      : await coreApi('api.contact_profile', { contact });
    if (selected.value === contact) {
      contactRecord.value = record;
      cacheProfile(contact, record);
    }
  } catch (e) {
    if (e?.name === 'AbortError' || e?.code === 20) return;
    if ([401, 403].includes(e?.status)) contactProfileCache.delete(contact);
    if (selected.value === contact) contactsError.value = e.message;
  } finally {
    if (profileController === controller) profileController = null;
  }
}
watch(selected, contact => {
  closeNotes(); closeTicket(); deliveriesOpen.value = false; panel.value = ''; linking.value = false;
  profileController?.abort();
  profileController = null;
  if (!contact || (contactSeed.value && contactSeed.value.name && contactSeed.value.name !== contact)) contactSeed.value = null;
  const cached = contact ? contactProfileCache.get(contact) : null;
  contactRecord.value = cached || (contact ? optimisticContactRecord(contactSeed.value) : null);
  initialReplyWindow.value = null;
  initialReaders.value = null;
  lastVisible.value = ''; visibleMessages.value = [];
  if (contact) loadProfile(contact);
}, { immediate: true });
watch([businessType, businessName], () => {
  closeNotes(); closeTicket(); panel.value = ''; linking.value = false;
  summaryOpen.value = false;
  lastVisible.value = "";
  visibleMessages.value = [];
  const currentScope = businessType.value && businessName.value ? JSON.stringify([businessType.value, businessName.value]) : "";
  if (currentScope && hydratedBusinessScope === currentScope) {
    hydratedBusinessScope = "";
    return;
  }
  hydratedBusinessScope = "";
  initialReplyWindow.value = null;
  initialReaders.value = null;
  if (currentScope && state.openingBusiness.value === currentScope) {
    ++contactRequest;
    linkedContacts.value = [];
    contactsError.value = "";
    contactsBusy.value = true;
    return;
  }
  loadBusinessContacts();
}, { immediate: true });
watch(state.openingBusiness, opening => {
  if (!opening && businessType.value && businessName.value && contactsBusy.value) {
    if (state.loadFailed.value) contactsBusy.value = false;
    else loadBusinessContacts();
  }
});
function readContactRoute() {
  if (location.hash.split('?')[0] !== '#/messages' || busy.value) return;
  const params = new URLSearchParams(location.hash.split('?')[1] || '');
  if (!businessName.value) {
    if (params.get('contact') === selected.value && params.get('notes') === '1' && !error.value) {
      openNotes();
      params.delete('notes');
      window.history.replaceState(null, '', '#/messages?' + params.toString());
    }
  }
}
// Back and forward between tabs open the routed thread.
function readThreadRoute() {
  if (location.hash.split('?')[0] !== '#/messages' || busy.value || !threadOpen.value) return;
  const key = new URLSearchParams(location.hash.split('?')[1] || '').get('thread');
  const thread = key && threads.items.value.find(item => item.key === key);
  if (thread && !threadMatches(thread, channel.value, state.endpoint.value)) state.openThread(thread);
}
watch([busy, selected], readContactRoute, { flush: 'post' });
const routeReaders = [readContactRoute, readThreadRoute, readInfoRoute];
onMounted(() => { readContactRoute(); readInfoRoute(); scheduleChatChunkPrefetch(); for (const read of routeReaders) { window.addEventListener('hashchange', read); window.addEventListener('popstate', read); } });
onBeforeUnmount(() => { ++contactRequest; profileController?.abort(); contactsController?.abort(); cancelChatChunkPrefetch(); for (const read of routeReaders) { window.removeEventListener('hashchange', read); window.removeEventListener('popstate', read); } });
// A chat that failed to open tries again when the connection or the tab comes back.
const loadFailed = state.loadFailed;
const loadFailedReason = computed(() => loadFailed.value?.status >= 500 ? "The server could not load this chat. Try again." : loadFailed.value?.message);
function retryChat() {
  contactsError.value = "";
  if (selected.value && !contactRecord.value) loadProfile(selected.value);
  return state.retryOpen();
}
useRealtimeRefresh([], [], ({ kinds }) => {
  if (loadFailed.value && !busy.value && (kinds.has('reconnect') || kinds.has('visible'))) return retryChat();
});
const moreSentinel = useLoadMore({ loading: busy, hasMore: () => state.pendingCursor.value, error: () => state.error.value, load: () => state.loadPending() })
</script>

<template>
  <section class="connected-inbox" :class="{ 'has-conversation': active, 'panel-overlay': !docked, 'is-pushing': pageMotion === 'push', 'is-popping': pageMotion === 'pop' }" aria-label="Business inbox">
    <StartConversation v-if="startOpen" :key="businessName + ':' + startContact + startTemplate + startBusiness" :template="startTemplate" :contact="startContact" :contact-label="startContactLabel" :channel="startChannel"
      :contacts="startBusiness ? linkedContacts : []"
      :business-doctype="startBusiness ? businessType : ''" :business-name="startBusiness ? businessName : ''" @close="startOpen = false" @sent="started" />

    <aside class="contact-directory">
      <InboxDirectory :selected="selected" :business-name="businessName" :business-type="businessType" :busy="busy"
        @business="openBusiness" @select="openContact" @start="openStart()" @navigate="state.clearSelection(false)" />
    </aside>

    <Transition name="relay-page" :css="isMobile" @before-enter="motion($event, 'push')" @after-enter="motion($event, '')" @enter-cancelled="motion($event, '')" @before-leave="motion($event, 'pop')" @after-leave="motion($event, '')" @leave-cancelled="motion($event, '')">
    <div v-if="active" class="connected-thread">
      <header class="conversation-heading">
        <Button class="mobile-only conversation-back" icon="chevron-left" aria-label="Back to conversations" title="Back to conversations" @click="state.clearSelection()" />
        <Avatar :label="title" aria-hidden="true" />
        <div class="conversation-title">
          <div class="conversation-title-top">
            <h2><button v-if="frappeContact || conversationContact || businessName" type="button" class="conversation-title-button hit-zone" aria-label="Open record details" @click="toggleInfo">{{ title }}</button><template v-else>{{ title }}</template></h2>
            <span v-if="doctypePill" class="conversation-doctype-pill">{{ doctypePill }}</span>
          </div>
          <p v-if="isMobile && whoLine && !businessName" class="conversation-channel-line conversation-who" :title="whoLine"><span v-if="whoName">{{ whoName }}</span><ContactEndpoints :phone="phone" :email="email" /><span v-if="channelCaption">{{ channelCaption }}</span></p>
          <div class="conversation-meta">
            <template v-if="businessName">
              <span v-if="groupPath" :title="groupPath">{{ groupPath }}</span>
              <span v-else-if="businessName !== title">{{ businessName }}</span>
            </template>
            <template v-else-if="!isMobile">
              <span v-if="whoLine" class="conversation-channel conversation-who" :title="whoLine"><span v-if="whoName">{{ whoName }}</span><ContactEndpoints :phone="phone" :email="email" /><span v-if="channelCaption">{{ channelCaption }}</span></span>
              <button v-if="otherLinks" type="button" class="conversation-linked" :aria-expanded="contextShown" @click="toggleContext">{{ otherLinks }}</button>
              <button v-if="canLink" type="button" class="conversation-linked" :aria-expanded="contextShown && linking" @click="openLinking">Not linked · Link</button>
            </template>
            <span v-if="optimisticChannels.length" class="conversation-header-channels" aria-label="Available channels">
              <span v-for="mark in optimisticChannels" :key="mark.channel + (mark.endpoint || '')" class="header-channel-badge" :data-provider="mark.provider" :title="mark.label"><FeatherIcon :name="mark.icon" :size="11" aria-hidden="true" /><span>{{ mark.provider || 'Chat' }}</span></span>
            </span>
          </div>
        </div>
        <div class="conversation-heading-actions">
          <button v-if="isMobile && canLink" type="button" class="conversation-linked mobile-link-button hit-zone" aria-label="Not linked. Link this chat to a record" @click="openLinking"><FeatherIcon name="link" :size="12" />Link</button>
          <span v-if="people.length" class="conversation-viewers" role="group" aria-label="Also viewing this chat"><UserAvatar v-for="person in people.slice(0, 3)" :key="person.name" class="viewer-avatar" size="sm" :user="person.name" :label="person.full_name || person.name" :title="'Also viewing: ' + (person.full_name || person.name) + (person.typing ? ' (typing)' : '')" /><span v-if="people.length > 3" class="viewer-more" :title="'Also viewing: ' + people.slice(3).map(person => person.full_name || person.name).join(', ')">+{{ people.length - 3 }}</span></span>
          <ConversationTools v-if="conversationContact" :key="conversationContact" :actions="menuActions" :menu-icon="isMobile ? 'more-vertical' : 'more-horizontal'">
            <Button v-if="!isMobile" icon="search" variant="ghost" aria-label="Search conversation" title="Search conversation" :aria-pressed="searchOpen" @click="togglePanel('search')" />
            <Button v-if="!isMobile && latestTicketMessage" class="header-ticket-btn" icon-left="ticket" label="Ticket" variant="subtle" aria-label="Create ticket" title="Create ticket from conversation" @click="openTicket(latestTicketMessage)" />
            <Button :icon="isMobile ? 'info' : 'panel-right'" variant="ghost" aria-label="Details" title="Record details" :aria-pressed="isMobile ? infoOpen : contextShown" @click="toggleInfo" />
          </ConversationTools>
          <template v-else>
            <Dropdown :options="menuActions"><Button :icon="isMobile ? 'more-vertical' : 'more-horizontal'" variant="ghost" aria-label="Conversation actions" title="Conversation actions" /></Dropdown>
            <Button :icon="isMobile ? 'info' : 'panel-right'" variant="ghost" aria-label="Details" title="Record details" :aria-pressed="isMobile ? infoOpen : contextShown" @click="toggleInfo" />
          </template>
        </div>
      </header>

      <div v-if="isMobile && (primary || otherLinks)" class="mobile-record-bar">
        <span v-if="primary" class="mobile-record-chip"><FeatherIcon :name="recordIcon(primary.doctype).icon" :size="14" />{{ primary.title }}<small>· {{ primary.doctype_label || primary.doctype }}</small></span>
        <button v-if="otherLinks" type="button" class="mobile-linked-chip" @click="openInfo()">{{ otherLinks }}</button>
      </div>

      <ThreadTabs v-if="threads.items.value.length" :threads="threads.items.value" :active="activeThread?.key" :busy="busy" :can-start="true"
        @select="chooseThread" @start="startInChat()" />

      <ConversationCases v-if="casesOpen && conversationContact" :key="conversationContact" :contact="conversationContact" v-bind="activeBusiness" @close="casesOpen = false" />
      <ConversationTopics v-if="topicsOpen && conversationContact" :key="conversationContact" :contact="conversationContact" v-bind="activeBusiness" :messages="contactRows" @close="topicsOpen = false" @open="focusMessage" />
      <ConversationDeliveries v-if="deliveriesOpen && conversationContact" :key="conversationContact" :contact="conversationContact" @close="deliveriesOpen = false" @open="focusMessage" />
      <ErrorMessage v-if="plainChatError(loadFailed ? '' : error) || contactsError" class="mx-4 mt-2" :message="plainChatError(loadFailed ? '' : error) || contactsError" />
      <p v-if="connectionError" role="status" class="relay-connection-state">{{ connectionError }}</p>
      <p v-if="notice" role="status" class="feedback-panel">{{ notice }}</p>
      <CreateTicketDialog v-if="ticketMessage" :key="ticketMessage.name" v-model="ticketOpen" :contact="ticketMessage.relay_contact || conversationContact" :message="ticketMessage" :messages="ticketMessages" :contact-name="title" @created="showToast('Ticket created', $event.href)" />

      <div class="conversation-body">
      <WorkspaceState v-if="loadFailed && !visibleRows.length" class="conversation-load-failed" title="Could not load messages" :description="loadFailedReason" icon="alert-circle">
        <Button label="Retry" variant="solid" icon-left="refresh-cw" :loading="busy" @click="retryChat" />
      </WorkspaceState>
      <WorkspaceState v-else-if="threadsFailed" class="conversation-load-failed"
        title="Could not load this chat" :description="plainChatError(threads.error.value) || 'Check your connection and try again.'" icon="alert-circle">
        <Button label="Retry" variant="solid" icon-left="refresh-cw" @click="threads.load()" />
      </WorkspaceState>
      <ThreadSkeleton v-else-if="!threadOpen && !noThreads" class="conversation-thread-loading" label="Loading conversation…" />
      <MessageThread v-else :key="active + ':' + channel + ':' + state.endpoint.value" :position="state.viewPosition.value"
        :newer="newer" :anchor="restored" :unread="state.firstUnread.value" :rows="visibleRows" :more="more" :busy="busy" :paging="paging" :paging-error="pagingError" :error="state.error.value" :emoji="emoji"
        :selected="active" :provider="provider" :one-channel="threadOpen" :initial-readers="initialReaders" :contact-name="activeContact?.label || title" :can-comment="true" :notes="threadNotes.items.value" :reply-closed="replyClosed" @note="startNote" @ticket="openTicket"
        @position="state.rememberPosition" @newer="loadNewer" @visible="lastVisible = $event"
        @visible-messages="visibleMessages = $event" @older="loadOlder" @retry-page="pagingError = ''" @reply="replyTo"
        @quote="openQuote" @reconcile="state.checkPending" @retry="retryMessage" @discard="state.deletePending" @send="send" @toast="showToast" />
      <p v-if="toast" class="chat-toast" role="status">{{ toast.text }}<template v-if="toast.href"> · <a :href="toast.href">Open</a></template></p>
      </div>

      <div v-if="state.pendingCursor.value" ref="moreSentinel" class="h-px" aria-hidden="true" />
      <Button v-if="newer || state.newArrivals.value || state.viewPosition.value?.atBottom === false" class="jump-latest" icon-left="arrow-down"
        :label="state.newArrivals.value ? `${state.newArrivals.value} new message${state.newArrivals.value === 1 ? '' : 's'}` : 'Go to latest'"
        :disabled="busy" @click="state.latest" />

      <EmailComposer v-if="!replyOff && source && channelCan(capabilities, provider, 'email_threading')" :key="source.name" :lock="lock" :mode="composeMode" :note-busy="noteBusy" @mode="setComposeMode">
        <template #note><NoteComposer :key="noteContact" :contact="noteContact" v-bind="noteBusiness" :messages="noteMessages" :reply-to="noteReply"
          @busy="noteBusy = $event" @added="showToast('Note added'); threadNotes.load()" @clear-messages="noteMessages = []" @clear-reply="noteReply = null" /></template>
      </EmailComposer>
      <MessageComposer v-else-if="source && (replyOff || channelEnabled(provider))" :key="source.channel + source.sender_endpoint" :off-text="replyOff" :lock="lock" :initial-reply-window="initialReplyWindow" :contact-name="activeThread?.contact_label || title" :mode="composeMode" :note-busy="noteBusy" @mode="setComposeMode" @template="startInChat(true)" @template-sent="templateSent" @closed="replyClosed = $event" @ai-sent="showToast('Sent to the AI'); threadNotes.load()">
        <template #note><NoteComposer :key="noteContact" :contact="noteContact" v-bind="noteBusiness" :messages="noteMessages" :reply-to="noteReply"
          @busy="noteBusy = $event" @added="showToast('Note added'); threadNotes.load()" @clear-messages="noteMessages = []" @clear-reply="noteReply = null" /></template>
      </MessageComposer>
      <div v-else-if="active && !loadFailed && !threadsFailed" class="composer-dock" :class="{ 'is-note': composeMode === 'note' }">
        <template v-if="composeMode === 'note' && noteContact">
          <div class="composer-note-head"><FeatherIcon name="lock" :size="16" /><span><strong>Internal note</strong><span>Only your team sees this</span></span><Button label="Back to reply" variant="ghost" :disabled="noteBusy" @click="setComposeMode('reply')" /></div>
          <NoteComposer :key="noteContact" :contact="noteContact" v-bind="noteBusiness" :messages="noteMessages" :reply-to="noteReply"
            @busy="noteBusy = $event" @added="showToast('Note added'); threadNotes.load()" @clear-messages="noteMessages = []" @clear-reply="noteReply = null" />
        </template>
        <div v-else-if="openingLoading" class="composer-writing composer-loading-bar" aria-hidden="true">
          <span class="composer-loading-pill" />
        </div>
        <div v-else class="composer-writing composer-closed composer-start">
          <ComposerMore v-if="noteContact" :actions="composerActions({ off: true, busy })" @action="setComposeMode('note')"><template #details>{{ noReplyCopy }}</template></ComposerMore>
          <p class="composer-closed-copy" role="status">{{ noReplyCopy }}</p>
          <Button v-if="canStartChat(replyContact)" icon-left="plus" :label="activeContact ? `Message ${activeContact.label}` : 'New message'" :disabled="busy || contactsBusy" @click="startInChat()" />
        </div>
      </div>

      <ConversationSummary v-if="summaryOpen && businessName && capabilities.ai" :business-doctype="businessType" :business-name="businessName"
        @close="summaryOpen = false" @open="focusMessage" />
    </div>
    <div v-else class="connected-thread whatsapp-empty-pane" aria-label="No open conversation">
      <WorkspaceState title="Choose a conversation" description="Select a business record on the left to view messages and reply." icon="message-circle" />
    </div>
    </Transition>

    <template v-if="active">
      <InternalNotes v-if="notesOpen" :key="conversationContact" :contact="conversationContact" @close="panel = ''" @open="focusMessage" @reply="startNote(null, $event)" @add="startNote()" />
      <MessageSearch v-if="searchOpen && selected && !businessName" :contact="selected" @close="panel = ''" @open="panel = ''; focusMessage($event)" />
      <BusinessMessageSearch v-if="searchOpen && businessName" :business-doctype="businessType" :business-name="businessName"
        @close="panel = ''" @open="panel = ''; focusMessage($event)" />
      <button v-if="contextShown && !docked && !isMobile" type="button" class="chat-drawer-backdrop" aria-label="Close details" @click="closeDetails" />
      <ChatPanel v-if="contextShown && !isMobile" :title="linking ? 'Link record' : 'Details'" :take-focus="panel === 'contact' || !docked" @close="closeDetails">
        <div v-if="!linking" class="contact-panel-summary">
          <Avatar :label="title" size="lg" aria-hidden="true" />
          <strong>{{ businessName ? title : personName || title }}</strong>
          <span v-if="doctypePill">{{ doctypePill }}</span>
          <div v-if="conversationContact" class="contact-panel-actions">
            <Button label="Notes" icon-left="message-square" size="xs" @click="openNotes" />
            <Button label="Cases" icon-left="briefcase" size="xs" @click="casesOpen = true" />
            <Dropdown :options="menuActions"><Button icon="more-horizontal" size="xs" aria-label="More conversation actions" title="More conversation actions" /></Dropdown>
          </div>
        </div>
        <ThreadDetails v-if="!linking" :threads="threads.items.value" :active="activeThread?.key" :busy="busy" :record="panelRecord" @select="chooseThread" />
        <ChatTickets v-if="!linking && conversationContact" :contact="conversationContact" />
        <ContactDetails v-if="frappeContact" :key="frappeContact + linking" compact :link="linking" :hide-details="!linking" :contact="frappeContact" @changed="linked" @close="closeDetails" />
        <p v-else-if="!businessName" class="contact-panel-empty">This chat has no linked Contact yet.</p>
      </ChatPanel>
    </template>

    <Transition name="relay-page">
      <ContactInfoPage v-if="isMobile && infoOpen && active" :title="title" :contact="frappeContact" :primary="contactRecord?.primary" :channel="channelLine" :link="linking"
        :can-organize="!!conversationContact" @close="closeInfo" @cases="infoAction(() => casesOpen = true)" @notes="infoAction(openNotes)" @changed="loadProfile(selected)">
        <ThreadDetails v-if="!linking" :threads="threads.items.value" :active="activeThread?.key" :busy="busy" :record="panelRecord" @select="infoAction(() => chooseThread($event))" />
        <ChatTickets v-if="!linking && conversationContact" :contact="conversationContact" />
      </ContactInfoPage>
    </Transition>
  </section>
</template>

<style scoped>
.conversation-body { position:relative; display:flex; flex:1; min-height:0; }
.conversation-body > :deep(.message-thread), .conversation-body > .conversation-load-failed { flex:1; min-width:0; }
.chat-toast { position:absolute; left:50%; bottom:16px; z-index:8; transform:translateX(-50%); padding:8px 14px; border-radius:999px; background:var(--ink-gray-9, #1f2328); color:var(--surface-white, #fff); font-size:12.5px; white-space:nowrap; box-shadow:0 4px 16px rgba(0, 0, 0, .2); animation:relay-fade-up 160ms ease-out; }
.chat-toast a { color:inherit; font-weight:600; text-decoration:underline; }
.contact-panel-summary { display:flex; flex-direction:column; align-items:center; gap:3px; padding:16px 14px; border-bottom:1px solid var(--relay-stroke); text-align:center; overflow-wrap:anywhere; }
.contact-panel-summary :deep(.relay-avatar) { width:48px; height:48px; margin-bottom:4px; border:0; border-radius:12px; font-size:17px; }
.contact-panel-summary strong { color:var(--relay-ink); font-size:14.5px; font-weight:600; }
.contact-panel-summary span { color:var(--relay-ink-soft); font-size:12px; }
.contact-panel-actions { display:flex; justify-content:center; gap:6px; margin-top:10px; }
.contact-panel-actions :deep(.relay-button) { min-height:28px; height:28px; border:1px solid var(--relay-stroke); background:var(--relay-layer); }
.contact-panel-empty { padding:14px 16px; color:var(--relay-ink-soft); font-size:12.5px; text-align:center; }
.contact-details { padding:0 14px 16px; }
.conversation-load-failed { flex:1; }
.conversation-who { display:flex; align-items:center; gap:8px; min-width:0; }
.conversation-who > :deep(*) { flex:none; margin:0; }
.conversation-who > :deep(*:last-child) { flex:0 1 auto; min-width:0; overflow:hidden; text-overflow:ellipsis; }
.header-ticket-btn { padding:0 9px !important; font-size:12px !important; }
.conversation-header-channels { display:inline-flex !important; align-items:center; gap:4px; flex:none; }
.header-channel-badge { display:inline-flex; align-items:center; gap:3px; height:17px; padding:0 6px; border-radius:4px; background:var(--relay-layer-strong); color:var(--relay-ink-3); font-size:10.5px; font-weight:500; }
.header-channel-badge[data-provider="WhatsApp"] { color:var(--relay-whatsapp); }
.header-channel-badge[data-provider="Telegram"] { color:var(--relay-telegram); }
.header-channel-badge[data-provider="Email"] { color:var(--relay-email); }
.composer-loading-bar { min-height:44px; align-items:center; padding:8px 14px; }
.composer-loading-pill { display:block; width:min(220px, 55%); height:12px; border-radius:6px; background:linear-gradient(90deg, var(--surface-gray-2), var(--surface-gray-3), var(--surface-gray-2)); background-size:220% 100%; animation:relay-skeleton 1.35s ease-in-out infinite; }
@media (prefers-reduced-motion: reduce) { .composer-loading-pill { animation:none; } }
</style>
