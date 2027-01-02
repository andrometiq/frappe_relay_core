import { resetRecipient } from '../services/recipientContext.js';
import { useRealtimeRefresh } from "./useRealtimeRefresh";
import { sha256Hex, randomUUID } from '../services/crypto.js';
import { computed, inject, onMounted, onBeforeUnmount, ref, watch } from "vue";
import { composerKinds, defaultSendSource } from "../services/enabledChannels.js";
import { coordinates } from "../components/formValidation";
import { coreApi, postForm, seedReaders } from "../services/coreApi";
import { messageData, objectValue } from "../components/messageContent";
import { closeRoute, openRoute } from "../useViewRoute.js";
import { announceOwnSend, recordOwnMessages } from "../services/ownSends.js";

// `threads`: the caller opens one thread (channel and contact endpoint) at a time with openThread, so opening a chat
// or a record loads no mixed timeline.
export function useMessages({ threads = false, onBusinessOpen = null } = {}) {
  const capabilities = inject('relayCapabilities', ref({}));
  const contacts = ref([]),
    query = ref(""),
    selected = ref(""),
    rows = ref([]),
    before = ref(null),
    more = ref(false);
  const ingestionCursor = ref('RELAY-MSG-0000000000');
  const attachment = ref(null);
  const pendingMessages=ref([]), pendingCursor=ref(null);
  const rowTime=row=>Date.parse(String(row.sent_at||row.creation||'').replace(' ','T'));
  // A pending or failed send sits at its own time among the loaded messages. One without a time goes last, and so does
  // a send still in this tab's queue: the server stamps its message only after the provider answers.
  const displayRows=computed(()=>{
    const merged=[...rows.value];
    for(const row of pendingMessages.value.filter(row=>row.scope===(selected.value||businessType.value+':'+businessName.value) && (!channel.value||row.channel===channel.value)
      && (!endpoint.value||row.sender_endpoint===endpoint.value))){
      const time=rowTime(row), index=Number.isNaN(time)||row.request&&row.status==='Sending'?-1:merged.findIndex(item=>rowTime(item)>time);
      if(index<0)merged.push(row);else merged.splice(index,0,row);
    }
    return merged;
  });
  function beginEmail(message, values, key) {
    const name='pending:email:'+key;
    let pending=pendingMessages.value.find(row=>row.name===name);
    if(!pending) {
      pendingMessages.value.push({name,scope:selected.value||businessType.value+':'+businessName.value,
        channel:message.channel,sender_endpoint:message.sender_endpoint,provider_context:message.provider_context,direction:'Outgoing',
        content:values.body,creation:new Date().toISOString(),_pending:true,
        emailRequest:key,emailSource:message.name});
      pending=pendingMessages.value.at(-1);
    }
    pending.status='Sending';
    return pending;
  }
  async function finishEmail(pending,result) {
    if(!result?.message){pending.status='Unconfirmed';return;}
    pending.status='Sent';
    if(pending.scope===(selected.value||businessType.value+':'+businessName.value))await refreshNew();
    // Retain the acknowledged bubble until its persisted message appears in history.
    pending.persistedMessage=result.message;
    if(rows.value.some(row=>row.name===result.message))pendingMessages.value=pendingMessages.value.filter(row=>row!==pending);
  }
  watch(rows,()=>{pendingMessages.value=pendingMessages.value.filter(pending=>!pending.persistedMessage||!rows.value.some(row=>row.name===pending.persistedMessage));});
  async function checkPending(message) {
    if(message.emailRequest && !message.action) {
      await run(async()=>{
        const result=await coreApi('email.send_status',{message:message.emailSource,request_key:message.emailRequest});
        if(result.message)await finishEmail(message,result);
        else notice.value='Email delivery is still unconfirmed. Checking status does not send again.';
      });
      return;
    }
    if(!message.action)return;
    await run(async()=>{
      const result=await coreApi('messaging.reconcile',{action:message.action},true);
      retireAction(result);
      if(result.status==='Submitted') {
        pendingMessages.value=pendingMessages.value.filter(row=>row.action!==message.action);
        await history();
      } else {
        message.error=result.error||null;
        if(result.error)notice.value=result.error;
        message.status=({Dispatching:'Sending',Rejected:'Failed',Uncertain:'Unconfirmed'})[result.status]||result.status;
        if(result.status==='Uncertain')notice.value='Delivery is still unconfirmed. This message has not been sent again.';
      }
    });
  }
  let pendingSequence = 0;
  async function restorePending(older=false, signal=null) {
    const sequence = ++pendingSequence;
    const scope=selected.value || (businessName.value ? businessType.value+':'+businessName.value : '');
    if(!scope)return;
    const values=businessName.value ? {business_doctype:businessType.value,business_name:businessName.value} : {contact:selected.value};
    const result=await apiRead('messaging.pending_messages',{...values,...(older&&pendingCursor.value?{before:pendingCursor.value}:{})},signal);
    if((selected.value || businessType.value+':'+businessName.value)!==scope || sequence!==pendingSequence)return;
    const items=result.items||[];
    pendingCursor.value=result.next||null;
    // Keep unresolved local HTTP attempts. Never turn recovery into another send.
    pendingMessages.value=[...pendingMessages.value.filter(row=>row.scope!==scope || (!row.action&&!items.some(item=>item.emailRequest&&item.emailRequest===row.emailRequest)) || (older&&row.action&&!items.some(item=>item.action===row.action))),
      ...items].sort((a,b)=>String(a.creation).localeCompare(String(b.creation)));
  }
  function retireAction(state) {
    if (!['Submitted','Rejected'].includes(state.status)) return;
    const index='relay-typed-result-'+state.action;
    const storage=sessionStorage.getItem(index);
    if(storage)sessionStorage.removeItem(storage);
    sessionStorage.removeItem(index);
  }
  async function retireCompletedActions() {
    const names=Object.keys(sessionStorage).filter(key=>key.startsWith('relay-typed-result-')).map(key=>key.slice('relay-typed-result-'.length));
    for(let i=0;i<names.length;i+=50){
      const result=await coreApi('messaging.action_snapshots',{names:JSON.stringify(names.slice(i,i+50))});
      result.items.forEach(retireAction);
    }
  }
  async function refreshPendingStatuses() {
    const generation=requestSequence, identity=conversationIdentity();
    await retireCompletedActions();
    if(generation!==requestSequence || identity!==conversationIdentity())return;
    const scope=selected.value||businessType.value+':'+businessName.value;
    const items=pendingMessages.value.filter(row=>row.scope===scope&&row.action).slice(0,50);
    if(!items.length)return;
    const result=await coreApi('messaging.action_snapshots',{names:JSON.stringify(items.map(row=>row.action))});
    if(generation!==requestSequence || identity!==conversationIdentity())return;
    const readableActions=new Set(result.items.map(item=>item.action));
    pendingMessages.value=pendingMessages.value.filter(row=>!items.includes(row)||readableActions.has(row.action));
    for(const state of result.items){
      const row=items.find(item=>item.action===state.action);if(!row)continue;
      row.status=({Submitted:'Sent',Dispatching:'Sending',Rejected:'Failed',Uncertain:'Unconfirmed'})[state.status]||state.status;
      row.error=state.error;row.persistedMessage=state.message;
    }
  }
  async function refreshMetadata() {
    const contact=selected.value;if(!contact)return;
    try {const result=await coreApi('api.conversation_channels',{contact});if(selected.value===contact)channels.value=result.items;}catch(e){if([401,403].includes(e.status)){channels.value=[];rows.value=[];clearRecipient();windows.clear();chatCacheClear();}}
  }
  const businessType = ref(""),
    businessName = ref(""),
    businessContext = ref(null),
    openingBusiness = ref(""),
    revalidating = ref(false);
  const CHAT_CACHE_MAX = 10;
  const chatCache = new Map();
  let navController = null, navToken = 0;
  function isAbortError(err) {
    return Boolean(err && (err.name === 'AbortError' || err.code === 20));
  }
  function abortNavigation() {
    navController?.abort();
    navController = null;
    ++navToken;
    revalidating.value = false;
  }
  function apiRead(method, values = {}, signal = null) {
    return signal ? coreApi(method, values, false, { signal }) : coreApi(method, values);
  }
  function chatCacheGet(key) {
    if (!key || !chatCache.has(key)) return null;
    const entry = chatCache.get(key);
    chatCache.delete(key);
    chatCache.set(key, entry);
    return entry;
  }
  function chatCacheSet(key, entry) {
    if (!key) return;
    chatCache.delete(key);
    chatCache.set(key, entry);
    while (chatCache.size > CHAT_CACHE_MAX) chatCache.delete(chatCache.keys().next().value);
  }
  function chatCacheClear() {
    chatCache.clear();
  }
  function currentCacheKey() {
    if (businessName.value) return 'business:' + JSON.stringify([businessType.value, businessName.value]);
    if (selected.value) return 'contact:' + selected.value;
    return '';
  }
  function rowsEqual(a, b) {
    if (a === b) return true;
    if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
    if (!a.length) return true;
    if (a[0]?.name !== b[0]?.name || a.at(-1)?.name !== b.at(-1)?.name) return false;
    try { return JSON.stringify(a) === JSON.stringify(b); } catch { return false; }
  }
  function snapshotCurrentChat(res = null) {
    const key = currentCacheKey();
    if (!key) return;
    const existing = chatCache.get(key);
    if (businessName.value) {
      if (!res && !rows.value.length && !existing) return;
      const activeKey = res
        ? (typeof res.active_thread === 'string' ? res.active_thread : res.active_thread?.key || '')
        : (existing?.activeThreadKey || '');
      const baseRes = res || existing?.res || null;
      const mergedRes = baseRes ? {
        ...baseRes,
        ...(businessContext.value && !businessContext.value._optimistic ? { context: businessContext.value } : {}),
        ...(rows.value.length ? {
          messages: {
            items: rows.value,
            first: before.value,
            last: last.value,
            has_more: more.value,
            has_newer: newer.value,
            ingestion_cursor: ingestionCursor.value,
          },
        } : {}),
      } : null;
      chatCacheSet(key, {
        kind: 'business',
        doctype: businessType.value,
        name: businessName.value,
        activeThreadKey: activeKey,
        res: mergedRes,
        context: businessContext.value && !businessContext.value._optimistic ? businessContext.value : (existing?.context || null),
        rows: rows.value.length ? [...rows.value] : (existing?.rows || []),
        before: before.value,
        last: last.value,
        more: more.value,
        newer: newer.value,
        ingestionCursor: ingestionCursor.value,
        channel: channel.value,
        endpoint: endpoint.value,
        source: source.value,
        viewPosition: viewPosition.value,
        restored: restored.value,
        firstUnread: firstUnread.value,
        savedAt: Date.now(),
      });
    } else if (selected.value && rows.value.length) {
      chatCacheSet(key, {
        kind: 'contact',
        contact: selected.value,
        rows: [...rows.value],
        before: before.value,
        last: last.value,
        more: more.value,
        newer: newer.value,
        ingestionCursor: ingestionCursor.value,
        channels: [...channels.value],
        channel: channel.value,
        endpoint: endpoint.value,
        source: source.value,
        viewPosition: viewPosition.value,
        restored: restored.value,
        firstUnread: firstUnread.value,
        savedAt: Date.now(),
      });
    }
  }
  const conversationIdentity = () => businessName.value
    ? JSON.stringify(['business',businessType.value,businessName.value])
    : selected.value ? JSON.stringify(['contact',selected.value]) : '';
  function historyRequest(values = {}, signal = null) {
    return businessName.value
      ? apiRead("business_inbox.messages", {
          doctype: businessType.value,
          name: businessName.value,
          ...values,
        }, signal)
      : apiRead("api.messages", { contact: selected.value, ...values }, signal);
  }
  const quoting = ref(false);
  // A source staff chose sends from its own channel; any other source lets the server pick the reply channel.
  const pinnedSource = ref(null);
  const source = ref(null),
    kind = ref("text"),
    body = ref(""),
    emoji = ref("👍"),
    latitude = ref(""),
    longitude = ref("");
  const contactName = ref(""),
    phone = ref(""),
    pollQuestion = ref(""),
    pollOptions = ref(["", ""]),
    busy = ref(false),
    error = ref(""),
    notice = ref("");
  // Sends in flight and their request keys. New incoming rows can refresh during a send.
  const sending = ref(0), sendingKeys = new Set();
  // An upload holds only the composer; the list, the thread and other chats stay usable.
  const uploading = ref(false);
  const newer = ref(false),
    last = ref(null),
    restored = ref(""),
    firstUnread = ref("");
  const windows = new Map(), preferredChannels = new Map();
  let restoredRefreshPending = false;
  const viewPosition = ref(null), newArrivals = ref(0), UNREAD_OFFSET = 56, SNAPSHOT_ROWS = 300;
  let bufferedArrivals = new Map();
  function clearArrivals() { bufferedArrivals.clear(); newArrivals.value=0; }
  const windowKey = () => businessName.value
    ? JSON.stringify(['business', businessType.value, businessName.value, channel.value, endpoint.value])
    : selected.value ? JSON.stringify(['contact', selected.value, channel.value, endpoint.value]) : '';
  // History filters of the open thread: our channel and, inside it, the contact endpoint.
  const threadFilter = () => ({ ...(channel.value ? { channel: channel.value } : {}), ...(endpoint.value ? { sender_endpoint: endpoint.value } : {}) });
  const draftFields = {body,kind,emoji,latitude,longitude,contactName,phone,pollQuestion,pollOptions,attachment,quoting,source};
  function clearRecipient() {
    resetRecipient(draftFields);
    error.value = ""; notice.value = "";
  }
  function saveWindow() {
    flushPosition();
    snapshotCurrentChat();
    const conversation=selected.value || businessType.value+':'+businessName.value;
    preferredChannels.delete(conversation);preferredChannels.set(conversation,channel.value);
    while(preferredChannels.size>30)preferredChannels.delete(preferredChannels.keys().next().value);
    const key = windowKey();
    if (!businessName.value || !key || !rows.value.length) return;
    windows.delete(key);
    windows.set(key, {rows: rows.value, before: before.value, last: last.value, ingestionCursor:ingestionCursor.value, more:more.value, newer:newer.value, position:viewPosition.value, arrivals:[...bufferedArrivals.values()]});
    while(windows.size>20) windows.delete(windows.keys().next().value);
  }
  function restoreWindow() {
    const saved=windows.get(windowKey());
    if (!saved) { viewPosition.value=null; return false; }
    ingestionCursor.value=saved.ingestionCursor||'RELAY-MSG-0000000000';rows.value=saved.rows;before.value=saved.before;last.value=saved.last;more.value=saved.more;newer.value=saved.newer;
    bufferedArrivals=new Map((saved.arrivals||[]).map(row=>[row.name,row]));newArrivals.value=bufferedArrivals.size;
    viewPosition.value=saved.position;restored.value=saved.position?.atBottom?'':saved.position?.name||'';
    if(!source.value && threads && channel.value)source.value=pinnedSource.value=threadSource(rows.value);
    else if(!businessName.value && !source.value)source.value=defaultSendSource(rows.value,capabilities.value);
    restoredRefreshPending = true;
    return true;
  }
  let positionTimer, pendingPosition, savedPosition = '', savedScope = '', savedAtBottom = false, savedMessage = '', savedOffset = 0;
  function flushPosition() {
    clearTimeout(positionTimer);
    if(!pendingPosition)return;
    const values=pendingPosition;pendingPosition=null;
    // A re-layout (e.g. toggling the details drawer) reports the same anchor or bottom state; only a real move is saved.
    const scope=values.business?JSON.stringify([values.doctype,values.name]):JSON.stringify([values.contact,values.channel]);
    const atBottom=Boolean(values.at_bottom);
    const position=JSON.stringify(values);
    if(position===savedPosition)return;
    if(scope===savedScope && ((atBottom && savedAtBottom) || (!atBottom && !savedAtBottom && values.message===savedMessage && Math.abs((values.offset||0)-savedOffset)<2)))return;
    savedPosition=position;
    savedScope=scope;savedAtBottom=atBottom;savedMessage=values.message;savedOffset=values.offset||0;
    const method=values.business?'business_inbox.save_view':'inbox.save_view';
    if(values.business)delete values.business;
    coreApi(method,values,true,{keepalive:true}).catch(()=>{});
  }
  function rememberPosition(value) {
    viewPosition.value=value;
    if(value.atBottom && !newer.value) showArrivals();
    if(businessName.value)pendingPosition={business:true,doctype:businessType.value,name:businessName.value,
      message:value.name,offset:value.offset,at_bottom:value.atBottom?1:0};
    else if(selected.value)pendingPosition={contact:selected.value,channel:channel.value,message:value.name,offset:value.offset,at_bottom:value.atBottom?1:0};
    else return;
    clearTimeout(positionTimer);positionTimer=setTimeout(flushPosition,800);
  }
  // An opening conversation may pass its view state request, started together with its other reads.
  async function restoreSavedView(usePreferred=false,savedRequest=null,signal=null) {
    if(!selected.value&&!businessName.value)return;
    const generation=++requestSequence;
    const identity=conversationIdentity();
    const saved=await (savedRequest||(businessName.value
      ? apiRead('business_inbox.view_state',{doctype:businessType.value,name:businessName.value},signal)
      : apiRead('inbox.view_state',{contact:selected.value,...(usePreferred?{}:{channel:channel.value})},signal)));
    if(generation!==requestSequence||identity!==conversationIdentity())return;
    if(!businessName.value&&usePreferred && saved.channel && channels.value.some(row=>row.value===saved.channel)){channel.value=saved.channel;clearRecipient();}
    // A contact conversation opens at its first unread message, otherwise at the newest one.
    const target=businessName.value ? !saved.atBottom && saved.name : saved.first_unread;
    if(!target){await history(false,false,signal);return;}
    const [checkpoint,page]=await Promise.all([historyRequest({limit:1,...threadFilter()},signal),
      businessName.value
        ? apiRead('business_inbox.message_context',{doctype:businessType.value,name:businessName.value,message:target},signal)
        : apiRead('api.message_context',{message:target,...(channel.value?{channel:channel.value}:{})},signal)]);
    if(generation!==requestSequence||identity!==conversationIdentity())return;
    ingestionCursor.value=checkpoint.ingestion_cursor||'RELAY-MSG-0000000000';
    rows.value=page.items;before.value=page.first;last.value=page.last;more.value=page.has_more;newer.value=page.has_newer;
    viewPosition.value=businessName.value ? saved : {name:target,offset:UNREAD_OFFSET,atBottom:false};
    restored.value=target;firstUnread.value=businessName.value ? '' : target;
    if(!source.value)source.value=defaultSendSource(rows.value,capabilities.value);
    updateChannels();
    snapshotCurrentChat();
  }
  function appendRows(items) {
    const combined = [...new Map([...rows.value, ...items].map(row=>[row.name,row])).values()]
      .sort((a,b)=>String(a.sent_at||a.creation).localeCompare(String(b.sent_at||b.creation))||a.name.localeCompare(b.name));
    rows.value = combined;
    before.value = rows.value[0]?.name;
    last.value = rows.value.at(-1)?.name || last.value;
    updateChannels();
  }
  function showArrivals() {
    if (!bufferedArrivals.size) return;
    appendRows([...bufferedArrivals.values()]);
    clearArrivals();
  }
  async function latest() {
    await run(async()=>{
      restored.value=''; viewPosition.value=null;
      // Every row up to the newest is loaded: show the buffered arrivals and scroll, without loading again.
      if(!newer.value) showArrivals();
      else {
        // Newer pages stop at once: a page landing after the latest page would add rows out of order.
        newer.value=false;
        const arrivals=[...bufferedArrivals.values()], identity=conversationIdentity();
        const loading=history(), generation=requestSequence;
        await loading;
        if(arrivals.length && generation===requestSequence && identity===conversationIdentity())appendRows(arrivals);
      }
    });
  }
  let requestSequence = 0;
  const connectionError = ref('');
  let refreshing = false, snapshotting = false, sweepQueued = false, quietReload = false;
  const changedQueued = new Set();
  function refreshError(err) {
    connectionError.value = err.message || 'Live updates unavailable.';
    if([401,403].includes(err.status)){rows.value=[];pendingMessages.value=[];clearArrivals();clearRecipient();windows.clear();chatCacheClear();}
  }
  async function refreshNew() {
    if (refreshing || busy.value || !(selected.value || businessName.value) || document.visibilityState !== 'visible') return;
    if (threads && !channel.value) return;
    const generation = requestSequence, identity = conversationIdentity();
    refreshing = true;
    restoredRefreshPending = false;
    try {
      if(!last.value||quietReload){const merge=quietReload&&!!last.value;quietReload=false;await history(false,merge);return;}
      let hasMore = true;
      while (hasMore) {
        const batch = await historyRequest({since:ingestionCursor.value,limit:50,...threadFilter()});
        if (generation !== requestSequence || identity !== conversationIdentity()) return;
        if (batch.items.length) {
          const known = new Set(rows.value.map(row=>row.name));
          // A row this read just brought is current, so a change event naming it needs no second read.
          for (const row of batch.items) { changedQueued.delete(row.name); if (!known.has(row.name)) bufferedArrivals.set(row.name,row); }
          newArrivals.value=bufferedArrivals.size;
          if(!newer.value && (!viewPosition.value || viewPosition.value.atBottom)) showArrivals();
        }
        ingestionCursor.value = batch.ingestion_cursor || ingestionCursor.value;
        hasMore = batch.has_more && batch.items.length > 0;
      }
      connectionError.value = '';
    } catch (err) {
      if (identity === conversationIdentity() && (generation === requestSequence || [401, 403].includes(err.status))) refreshError(err);
    } finally {
      refreshing = false;
      if (restoredRefreshPending) await refreshVisible();
    }
  }
  // A reconnect or a return to the tab re-reads the newest loaded rows once. A live event re-reads only the loaded
  // messages it names; its new messages come from the ingestion cursor instead.
  async function drainSnapshots() {
    if (snapshotting) return;
    if (busy.value) { actionRefreshPending=true; return; }
    if (!conversationIdentity() || document.visibilityState !== 'visible') return;
    const generation = requestSequence, identity = conversationIdentity();
    const current = () => generation === requestSequence && identity === conversationIdentity();
    const candidates = [...(sweepQueued ? [...rows.value.slice(-SNAPSHOT_ROWS), ...bufferedArrivals.values()] : []),
      ...[...rows.value, ...bufferedArrivals.values()].filter(row=>changedQueued.has(row.name))];
    const allNames = [...new Set(candidates.filter(row=>!row._pending).map(row=>row.name))];
    sweepQueued=false; changedQueued.clear();
    if (!allNames.length) return;
    snapshotting=true;
    try {
      const snapshots = [];
      for(let offset=0;offset<allNames.length;offset+=150){
        if(!current())return;
        const requests=[];
        for(let start=offset;start<Math.min(offset+150,allNames.length);start+=50){
          const names=JSON.stringify(allNames.slice(start,start+50));
          requests.push(businessName.value ? historyRequest({names,limit:50})
            : coreApi('api.message_snapshots',{contact:selected.value,names}));
        }
        // Wait for the entire wave even on failure, keeping the global limit at three.
        const results=await Promise.allSettled(requests);
        if(!current())return;
        const failed=results.find(result=>result.status==='rejected');
        if(failed)throw failed.reason;
        for(const result of results)snapshots.push(...result.value.items);
      }
      if(!current())return;
      const updated = new Map(snapshots.map(row=>[row.name,row]));
      const checked = new Set(allNames);
      if(source.value && checked.has(source.value.name) && !updated.has(source.value.name))source.value=null;
      // Merge into current rows: a new arrival during this sweep must survive it.
      const merge = items => items.filter(row=>!checked.has(row.name)||updated.has(row.name))
        .map(row=>updated.has(row.name) && JSON.stringify(updated.get(row.name))!==JSON.stringify(row)?updated.get(row.name):row);
      rows.value=merge(rows.value);
      bufferedArrivals=new Map(merge([...bufferedArrivals.values()]).map(row=>[row.name,row]));
      newArrivals.value=bufferedArrivals.size;
    } catch(err) {
      if(current())refreshError(err);
    } finally {
      snapshotting=false;
      if(sweepQueued || changedQueued.size) void drainSnapshots();
    }
  }
  async function refreshLive() {
    await refreshNew();
    void drainSnapshots();
  }
  async function refreshVisible() {
    sweepQueued=true;
    await refreshLive();
  }
  async function refreshDetails(kinds) {
    if(busy.value || sending.value){actionRefreshPending=true;kinds.forEach(kind=>deferredKinds.add(kind));return;}
    const generation=requestSequence, identity=conversationIdentity();
    const current=()=>generation===requestSequence && identity===conversationIdentity();
    if(kinds.has('reconnect') || kinds.has('visible') || kinds.has('message_actions')) {
      windows.clear();
      if(kinds.has('reconnect'))chatCacheClear();
      try { await restorePending(); } catch(e) { if(current() && [401,403].includes(e.status))refreshError(e); }
      if(!current())return;
      await refreshPendingStatuses().catch(()=>{});
    }
    if(current() && (kinds.has('reconnect') || kinds.has('visible') || kinds.has('contacts'))) await refreshMetadata();
  }
  // A delivery receipt re-reads only the messages it names; it brings no new message.
  useRealtimeRefresh(['Relay Message','Relay Contact'],['messages','receipts','contacts','message_actions','permissions'],async({kinds,messages})=>{
    if(document.visibilityState !== 'visible')return;
    if(kinds.has('reconnect'))pagingError.value='';
    if(kinds.has('permissions')){++requestSequence;windows.clear();quietReload=true;}
    if(kinds.has('permissions'))chatCacheClear();
    // Queued before a busy return, so the refresh after the action still re-reads them.
    if(kinds.has('reconnect') || kinds.has('visible'))sweepQueued=true;
    for(const name of messages||[])changedQueued.add(name);
    if(busy.value){actionRefreshPending=true;kinds.forEach(kind=>deferredKinds.add(kind));return;}
    if(kinds.has('reconnect') || kinds.has('visible') || kinds.has('messages') || kinds.has('permissions') || kinds.has('message_actions')) await refreshLive();
    else if(kinds.has('receipts')) void drainSnapshots();
    // Recovery and metadata must not hold up the queue's next incoming message.
    void refreshDetails(kinds).catch(()=>{});
  },40);
  // Events held back during an action or a send run once it ends: the new rows, then only the details they named.
  let actionRefreshPending = false, deferredKinds = new Set();
  async function refreshActionState() {
    if (busy.value || sending.value) { actionRefreshPending = true; return; }
    actionRefreshPending = false;
    const kinds = deferredKinds;
    deferredKinds = new Set();
    await refreshLive();
    if (kinds.size) await refreshDetails(kinds);
  }
  watch(() => busy.value || sending.value > 0, value => {
    if (!value && actionRefreshPending) refreshActionState().catch(()=>{});
  });
  onBeforeUnmount(() => { flushPosition(); abortNavigation(); ++requestSequence; });
  const sourceContext = computed(() =>
    objectValue(source.value?.provider_context),
  );
  const kinds = computed(() => composerKinds(capabilities.value, sourceContext.value));

  const call = (method, values, write) =>
    coreApi(method.replace("relay_core.", ""), values, write);
  async function run(work) {
    if (busy.value) return;
    busy.value = true;
    error.value = "";
    notice.value = "";
    try {
      await work();
    } catch (e) {
      error.value = e.message;
    } finally {
      busy.value = false;
      if (restoredRefreshPending) await refreshVisible();
    }
  }
  const previousContacts = ref(null),
    nextContacts = ref(null),
    channel = ref(""),
    // The contact endpoint of the open thread inside `channel`; empty shows every endpoint.
    endpoint = ref(""),
    channels = ref([]),
    starred = ref(false),
    directoryMode = ref('all'),
    folder = ref(""),
    team = ref("");
  let directorySequence=0, searchTimer;
  watch(query,()=>{++directorySequence;clearTimeout(searchTimer);searchTimer=setTimeout(()=>findContacts(),300)});
  onBeforeUnmount(()=>{clearTimeout(searchTimer);++directorySequence});
  async function findContacts(cursor = {}) {
    const generation=++directorySequence;
    try {
      const page = await call("relay_core.inbox.directory", {
        query: query.value, starred:starred.value?1:0,folder:folder.value,team:team.value,mode:directoryMode.value,...cursor,
      });
      if(generation!==directorySequence)return;
      contacts.value=page.items;previousContacts.value=page.previous;nextContacts.value=page.next;
    }catch(e){if(generation===directorySequence)error.value=e.message;}
  }

  async function runNavigation(work, { silent = false } = {}) {
    abortNavigation();
    const controller = typeof AbortController === 'function' ? new AbortController() : null;
    navController = controller;
    const token = ++navToken;
    const signal = controller?.signal || null;
    error.value = "";
    notice.value = "";
    loadFailed.value = null;
    if (silent) revalidating.value = true;
    else busy.value = true;
    try {
      await work({ token, signal, isCurrent: () => token === navToken });
    } catch (e) {
      if (isAbortError(e) || token !== navToken) return;
      if ([401, 403].includes(e?.status)) {
        chatCacheClear();
        windows.clear();
        rows.value = [];
        pendingMessages.value = [];
        source.value = null;
        clearArrivals();
        clearRecipient();
      }
      if (!silent || !rows.value.length || [401, 403].includes(e?.status)) {
        loadFailed.value = { status: e?.status || 0, message: e?.message || 'Could not load chat.' };
        error.value = e?.message || 'Could not load chat.';
      } else {
        connectionError.value = e?.message || 'Live updates unavailable.';
      }
    } finally {
      if (token === navToken) {
        if (navController === controller) navController = null;
        busy.value = false;
        revalidating.value = false;
        if (restoredRefreshPending) await refreshVisible();
      }
    }
  }
  // Opens one thread: its channel and contact endpoint. It opens at its first unread message, else at its newest one.
  // The thread's newest message is the reply source, so a reply goes back on the same channel to the same endpoint.
  function openThread(thread) {
    if (!thread) return;
    if (channel.value === thread.channel && endpoint.value === (thread.endpoint || '') && (rows.value.length || last.value)) return;
    clearRecipient();saveWindow();clearArrivals();++requestSequence;
    channel.value=thread.channel;endpoint.value=thread.endpoint||'';
    rows.value=[];source.value=null;pinnedSource.value=null;quoting.value=false;viewPosition.value=null;
    restored.value='';firstUnread.value='';newArrivals.value=0;before.value=null;last.value=null;newer.value=false;more.value=false;
    if (restoreWindow()) { abortNavigation(); busy.value = false; loadFailed.value = null; return refreshVisible(); }
    return runNavigation(async ({ signal, isCurrent }) => {
      await history(false, false, signal);
      if (!isCurrent()) return;
      const unread = thread.first_unread;
      if (unread && rows.value.some(row => row.name === unread)) {
        firstUnread.value = unread; restored.value = unread;
        viewPosition.value = { name: unread, offset: UNREAD_OFFSET, atBottom: false };
      }
      snapshotCurrentChat();
    });
  }

  // The newest page refreshes the newest rows in place; older loaded rows stay, so a quiet reload never moves the reader.
  function mergeNewest(items) {
    const index = rows.value.findIndex((row) => row.name === items[0]?.name);
    if (index < 0) return items;
    const shown = new Map(rows.value.map((row) => [row.name, row]));
    return [...rows.value.slice(0, index), ...items.map((row) => (shown.has(row.name) ? Object.assign(shown.get(row.name), row) : row))];
  }

  async function history(older = false, merge = false, signal = null) {
    const generation = ++requestSequence,
      identity = conversationIdentity();
    const page = await historyRequest({
      limit: 50,
      ...threadFilter(),
      ...(older && before.value ? { before: before.value } : {}),
    }, signal);
    if (generation !== requestSequence || identity !== conversationIdentity()) return;
    // An older page only adds rows above: loaded rows stay, so nothing below needs loading again.
    const seen = new Set((older ? rows.value : []).map((row) => row.name));
    rows.value = older ? [...page.items.filter((row) => !seen.has(row.name)), ...rows.value] : merge ? mergeNewest(page.items) : page.items;
    if(!older){clearArrivals();ingestionCursor.value=page.ingestion_cursor||'RELAY-MSG-0000000000';}
    if (!merge) before.value = page.first;
    if (!older) { last.value = page.last; newer.value = false; }
    if (!merge) more.value = page.has_more;
    updateChannels();
    if (!older && !source.value && threads && channel.value) source.value = pinnedSource.value = threadSource(rows.value);
    else if (!older && !source.value && !businessName.value) source.value = defaultSendSource(rows.value, capabilities.value);
    if (!older) snapshotCurrentChat();
  }
  // The open thread's newest sent or received message; every message of a thread has its channel and endpoint.
  const threadSource = items => items.findLast(row => !row._pending && row.channel === channel.value && (row.sender_endpoint || '') === endpoint.value) || null;
  function updateChannels() {
    if(channel.value)return;
    const choices=new Map(channels.value.map(row=>[row.value,row]));
    for(const row of rows.value)if(!choices.has(row.channel))choices.set(row.channel,{value:row.channel,label:objectValue(row.provider_context).provider||row.channel});
    channels.value=[...choices.values()];
  }

  function open(contact) {
    if (!contact) return;
    clearRecipient();saveWindow();clearArrivals();
    ++requestSequence;
    openingBusiness.value = "";
    businessName.value = "";
    businessType.value = "";
    businessContext.value = null;
    restored.value = "";firstUnread.value = "";
    viewPosition.value=null;newArrivals.value=0;
    newer.value = false;
    last.value = null;
    ingestionCursor.value = 'RELAY-MSG-0000000000';
    attachment.value = null;
    selected.value = contact;
    source.value = null;
    pinnedSource.value = null;
    quoting.value = false;
    rows.value = [];
    before.value = null;
    more.value = false;
    body.value = "";
    channel.value = threads ? "" : preferredChannels.get(contact)||"";
    endpoint.value = "";
    channels.value = [];
    clearRecipient();
    const cached = chatCacheGet('contact:' + contact);
    const cacheHit = Boolean(cached && Array.isArray(cached.rows) && cached.rows.length);
    if (cacheHit) {
      rows.value = [...cached.rows];
      before.value = cached.before ?? cached.rows[0]?.name ?? null;
      last.value = cached.last ?? cached.rows.at(-1)?.name ?? null;
      more.value = Boolean(cached.more);
      newer.value = Boolean(cached.newer);
      ingestionCursor.value = cached.ingestionCursor || cached.rows.at(-1)?.name || 'RELAY-MSG-0000000000';
      channels.value = Array.isArray(cached.channels) ? [...cached.channels] : [];
      channel.value = cached.channel || '';
      endpoint.value = cached.endpoint || '';
      source.value = cached.source || (threads && channel.value ? threadSource(rows.value) : defaultSendSource(rows.value, capabilities.value));
      if (threads && channel.value) pinnedSource.value = source.value;
      viewPosition.value = cached.viewPosition || null;
      restored.value = cached.restored || '';
      firstUnread.value = cached.firstUnread || '';
    }
    const identity = conversationIdentity();
    return runNavigation(async ({ signal, isCurrent }) => {
      const saved = threads ? null : apiRead('inbox.view_state', { contact }, signal);
      saved?.catch(() => {});
      const [metadata] = await Promise.all([
        apiRead('api.conversation_channels', { contact }, signal),
        restorePending(false, signal),
      ]);
      if (!isCurrent() || identity !== conversationIdentity()) return;
      channels.value = metadata.items;
      if (!threads) {
        await restoreSavedView(true, saved, signal);
      } else if (cacheHit && channel.value) {
        await history(false, false, signal);
      }
      if (isCurrent() && identity === conversationIdentity()) snapshotCurrentChat();
    }, { silent: cacheHit });
  }
  // A conversation that failed to open stays open with a retry; only a missing or forbidden one leaves.
  const loadFailed = ref(null);
  function loading(work) {
    loadFailed.value = null;
    return async () => {
      try { await work(); }
      catch (e) { loadFailed.value = { status: e.status || 0, message: e.message }; throw e; }
    };
  }
  function retryOpen() {
    if (selected.value) return open(selected.value);
    if (businessName.value) return openBusiness(businessType.value, businessName.value, false);
  }
  function businessRoute(doctype, name, replace = false) {
    const params = new URLSearchParams({ business_doctype: doctype, business_name: name });
    openRoute("#/messages?" + params.toString(), replace);
  }
  function clearSelection(updateRoute = true) {
    clearRecipient();saveWindow();clearArrivals();abortNavigation();++requestSequence;loadFailed.value=null;busy.value=false;
    openingBusiness.value="";
    selected.value="";businessName.value="";businessType.value="";businessContext.value=null;
    rows.value=[];source.value=null;pinnedSource.value=null;quoting.value=false;endpoint.value="";if(threads)channel.value="";
    if(updateRoute && location.hash.split('?')[0]==='#/messages')closeRoute("#/messages");
  }
  function isOpenFallbackError(err) {
    return err?.status === 404 || err?.status === 501 || err?.exceptionType === 'NotImplementedError'
      || /unexpected method|not implemented|has no attribute|failed to get method/i.test(String(err?.message || ''));
  }
  function hydrateOpen(res, { revalidate = false } = {}) {
    if (!res || typeof res !== 'object') return;
    if (res.context !== undefined) businessContext.value = res.context;
    const threadList = Array.isArray(res.threads) ? res.threads : (res.threads?.items || []);
    const active = typeof res.active_thread === 'string'
      ? (threadList.find(item => item.key === res.active_thread) || null)
      : (res.active_thread || null);
    const sameThread = Boolean(
      revalidate && active && channel.value === (active.channel || '') && endpoint.value === (active.endpoint || ''),
    );
    if (active) {
      channel.value = active.channel || '';
      endpoint.value = active.endpoint || '';
    }
    const page = Array.isArray(res.messages)
      ? { items: res.messages, has_more: false, has_newer: false, first: res.messages[0]?.name || null, last: res.messages.at(-1)?.name || null, ingestion_cursor: res.messages.at(-1)?.name || 'RELAY-MSG-0000000000' }
      : (res.messages || null);
    if (page) {
      const items = page.items || [];
      const unchanged = sameThread && rowsEqual(rows.value, items);
      if (!unchanged) {
        clearArrivals();
        const mergeInPlace = sameThread && rows.value.length > items.length && items.length > 0;
        rows.value = mergeInPlace ? mergeNewest(items) : items;
        ingestionCursor.value = page.ingestion_cursor || items.at(-1)?.name || 'RELAY-MSG-0000000000';
        if (!mergeInPlace) before.value = page.first ?? items[0]?.name ?? null;
        last.value = page.last ?? items.at(-1)?.name ?? null;
        if (!mergeInPlace) more.value = Boolean(page.has_more);
        newer.value = Boolean(page.has_newer);
      } else {
        ingestionCursor.value = page.ingestion_cursor || ingestionCursor.value;
      }
      updateChannels();
      if (threads && channel.value) source.value = pinnedSource.value = threadSource(rows.value);
      else if (!businessName.value) source.value = defaultSendSource(rows.value, capabilities.value);
      if (!sameThread) {
        const unread = active?.first_unread;
        if (unread && rows.value.some(row => row.name === unread)) {
          firstUnread.value = unread; restored.value = unread;
          viewPosition.value = { name: unread, offset: UNREAD_OFFSET, atBottom: false };
        } else {
          firstUnread.value = ''; restored.value = ''; viewPosition.value = null;
        }
      }
    }
    if (res.pending !== undefined) {
      ++pendingSequence;
      const scope = selected.value || (businessName.value ? businessType.value + ':' + businessName.value : '');
      const pendingPage = Array.isArray(res.pending) ? { items: res.pending, next: null } : (res.pending || {});
      const pendingItems = pendingPage.items || [];
      pendingCursor.value = pendingPage.next || null;
      if (scope) {
        pendingMessages.value = [
          ...pendingMessages.value.filter(row => row.scope !== scope || (!row.action && !pendingItems.some(item => item.emailRequest && item.emailRequest === row.emailRequest))),
          ...pendingItems,
        ].sort((a, b) => String(a.creation).localeCompare(String(b.creation)));
      }
    }
    if (!onBusinessOpen && res.readers !== undefined && rows.value.length) {
      const names = rows.value.filter(row => !row._pending).map(row => row.name).slice(-150);
      const seed = typeof seedReaders === 'function' ? seedReaders : coreApi?.seedReaders;
      if (seed && names.length) seed(names, res.readers);
    }
  }
  function optimisticBusinessContext(doctype, name, record) {
    if (!record || typeof record !== 'object') return null;
    const channelsList = Array.isArray(record.threads) && record.threads.length
      ? record.threads
      : Array.isArray(record.channels) && record.channels.length
        ? record.channels
        : record.channel ? [{ channel: record.channel, provider: record.provider || '' }] : [];
    const groups = Array.isArray(record.groups) ? record.groups : [];
    const groupingValue = record.grouping_value || record.group || groups.map(g => g?.value || g).filter(Boolean).join(' › ');
    return {
      name,
      title: record.label || record.title || name,
      doctype,
      doctype_label: record.doctype_label || doctype,
      grouping_value: groupingValue,
      groups,
      channels: channelsList,
      _optimistic: true,
    };
  }
  function openBusiness(doctype, record, updateRoute = true) {
    const name = typeof record === 'string' ? record : (record?.name || record?.record || '');
    if (!doctype || !name) return;
    const switching = !!(selected.value || businessName.value);
    clearRecipient(); saveWindow(); clearArrivals();
    const generation = ++requestSequence;
    const scopeKey = JSON.stringify([doctype, name]);
    const cacheKey = 'business:' + scopeKey;
    const params = new URLSearchParams(location.hash.split('?')[1] || '');
    const routedThread = params.get('business_doctype') === doctype && params.get('business_name') === name
      ? (params.get('thread') || '') : '';
    const cached = chatCacheGet(cacheKey);
    const cacheHitRes = Boolean(cached?.res && (!routedThread || cached.activeThreadKey === routedThread));
    const cacheHitFallback = Boolean(!cacheHitRes && cached && Array.isArray(cached.rows) && cached.rows.length && (!routedThread || !threads));
    const cacheHit = cacheHitRes || cacheHitFallback;

    openingBusiness.value = scopeKey;
    selected.value = "";
    businessType.value = doctype;
    businessName.value = name;
    rows.value = [];
    source.value = null;
    pinnedSource.value = null;
    quoting.value = false;
    attachment.value = null;
    body.value = "";
    before.value = null;
    last.value = null;
    ingestionCursor.value = 'RELAY-MSG-0000000000';
    newer.value = false;
    restored.value = ""; firstUnread.value = "";
    viewPosition.value = null;
    more.value = false;
    channel.value = "";
    endpoint.value = "";
    channels.value = [];
    clearRecipient();

    if (cacheHitRes) {
      hydrateOpen(cached.res);
      if (typeof onBusinessOpen === 'function') onBusinessOpen(cached.res, { doctype, name, scope: scopeKey, fromCache: true });
    } else if (cacheHitFallback) {
      businessContext.value = cached.context || optimisticBusinessContext(doctype, name, record);
      rows.value = [...cached.rows];
      before.value = cached.before ?? cached.rows[0]?.name ?? null;
      last.value = cached.last ?? cached.rows.at(-1)?.name ?? null;
      more.value = Boolean(cached.more);
      newer.value = Boolean(cached.newer);
      ingestionCursor.value = cached.ingestionCursor || cached.rows.at(-1)?.name || 'RELAY-MSG-0000000000';
      channel.value = cached.channel || '';
      endpoint.value = cached.endpoint || '';
      source.value = cached.source || null;
      viewPosition.value = cached.viewPosition || null;
      restored.value = cached.restored || '';
      firstUnread.value = cached.firstUnread || '';
    } else {
      businessContext.value = cached?.context || optimisticBusinessContext(doctype, name, record);
    }

    if (updateRoute) businessRoute(doctype, name, switching);
    const identity = conversationIdentity();
    return runNavigation(async ({ signal, isCurrent }) => {
      try {
        try {
          const res = await apiRead('business_inbox.open', {
            business_doctype: doctype,
            business_name: name,
            ...(routedThread ? { thread: routedThread } : {}),
            limit: 50,
          }, signal);
          if (!isCurrent() || generation !== requestSequence || identity !== conversationIdentity()) return;
          hydrateOpen(res, { revalidate: cacheHitRes });
          snapshotCurrentChat(res);
          if (typeof onBusinessOpen === 'function') onBusinessOpen(res, { doctype, name, scope: scopeKey, revalidate: cacheHitRes });
          return;
        } catch (e) {
          if (isAbortError(e) || !isCurrent() || generation !== requestSequence || identity !== conversationIdentity()) return;
          if (!isOpenFallbackError(e)) throw e;
        }
        if (openingBusiness.value === scopeKey) openingBusiness.value = '';
        const ctx = await apiRead('business_inbox.context', { doctype, name }, signal);
        if (!isCurrent() || identity !== conversationIdentity()) return;
        businessContext.value = ctx;
        if (!threads) {
          if (!cacheHitFallback && !restoreWindow()) await restoreSavedView(false, null, signal);
          else await refreshVisible();
        }
        if (!isCurrent() || identity !== conversationIdentity()) return;
        await restorePending(false, signal);
        if (isCurrent() && identity === conversationIdentity()) snapshotCurrentChat();
      } finally {
        if (openingBusiness.value === scopeKey && isCurrent()) openingBusiness.value = '';
      }
    }, { silent: cacheHit });
  }
  // Paging has its own flag: it must not disable the chat or wait for a send.
  // A failed page shows its own retry and does not block the chat.
  const paging = ref(false), pagingError = ref("");
  async function page(work) {
    if (paging.value) return;
    paging.value = true;
    pagingError.value = "";
    try { await work(); } catch (e) { pagingError.value = e.message || "Could not load messages"; } finally { paging.value = false; }
  }
  const loadOlder = () => page(() => history(true));
  async function loadNewer() {
    await page(async () => {
      const generation = requestSequence, identity = conversationIdentity();
      const page = await historyRequest({
        after: last.value,
        limit: 50,
        ...threadFilter(),
      });
      // A page for a chat the user has left must not land in the open chat.
      if (generation !== requestSequence || identity !== conversationIdentity()) return;
      const seen = new Set(rows.value.map((row) => row.name));
      rows.value = [...rows.value, ...page.items.filter((row) => !seen.has(row.name))];
      last.value = page.last || last.value;
      newer.value = page.has_more;
      for(const row of rows.value)bufferedArrivals.delete(row.name);
      newArrivals.value=bufferedArrivals.size;
      if(!newer.value && viewPosition.value?.atBottom)showArrivals();
    });
  }
  function reply(message) {
    if(businessName.value && (source.value?.channel!==message.channel || source.value?.sender_endpoint!==message.sender_endpoint)) {
      clearRecipient();
    }
    source.value = message;
    quoting.value = true;
  }
  function selectRecipient(message) {
    clearRecipient();
    source.value = message || null;
    pinnedSource.value = source.value;
  }
  async function focusMessage(message) {
    await run(async () => {
      const business={doctype:businessType.value,name:businessName.value};
      const page = business.name
        ? await coreApi('business_inbox.message_context',{...business,message})
        : await coreApi('api.message_context', { message });
      // With threads, the message's own thread opens around it and its newest message is the reply source.
      const target = page.items.find(row => row.name === message);
      const items = threads && target ? page.items.filter(row => row.channel === target.channel && row.sender_endpoint === target.sender_endpoint) : page.items;
      if (threads && target && (channel.value !== target.channel || endpoint.value !== (target.sender_endpoint || ''))) {
        clearRecipient(); clearArrivals(); channel.value = target.channel; endpoint.value = target.sender_endpoint || '';
      }
      const first = threads ? items[0]?.name : page.first, newest = threads ? items.at(-1)?.name : page.last;
      if(business.name){
        ++requestSequence;
        rows.value=items;before.value=first;last.value=newest;
        more.value=page.has_more;newer.value=page.has_newer;restored.value=message;
        if (threads) { source.value = pinnedSource.value = threadSource(items); updateChannels(); return; }
        if(target && (source.value?.channel!==target.channel || source.value?.sender_endpoint!==target.sender_endpoint)) clearRecipient();
        source.value=target||source.value;
        updateChannels();return;
      }
      const changed = selected.value !== page.contact || !!businessName.value;
      if (changed) {clearRecipient();clearArrivals();}
      ++requestSequence;
      businessName.value = '';
      selected.value = page.contact;
      if (!threads || !target) { channel.value = ''; endpoint.value = ''; }
      rows.value = items;
      before.value = first;
      last.value = newest;
      more.value = page.has_more;
      newer.value = page.has_newer;
      restored.value = message;
      if (threads && target) source.value = pinnedSource.value = threadSource(items);
      else if (!quoting.value) source.value = target;
      updateChannels();
      // A chat opened at a message starts its live updates from now, not from the first message ever.
      if (changed) {
        const identity = conversationIdentity(), checkpoint = await historyRequest({ limit: 1 });
        if (identity !== conversationIdentity()) return;
        ingestionCursor.value = checkpoint.ingestion_cursor || 'RELAY-MSG-0000000000';
      }
    });
  }
  async function openQuote(message) {
    let target;
    await run(async () => {
      const result = await coreApi('api.quoted_message', { message: message.name });
      target = result.message;
      if (!target) notice.value = 'The original message is not available in Relay history.';
    });
    if (target) await focusMessage(target);
  }
  async function send(
    message = source.value,
    action = kind.value,
    data = null,
  ) {
    if (!message) return;
    const submitted = {conversation:conversationIdentity()};
    const typed = !data;
    if (!data) {
      if (["photo", "video", "audio", "voice", "document"].includes(action)) {
        if (!attachment.value) {
          error.value = "Choose an attachment first.";
          return;
        }
        data = {
          attachment: attachment.value.name,
          caption:
            sourceContext.value.provider === "WhatsApp" &&
            ["audio", "voice"].includes(action)
              ? ""
              : body.value,
        };
      }
      if (action === "text") data = { text: body.value };
      if (action === "text" && !data.text.trim()) return;
      if (action === "sticker") {
        const media = messageData(message).media || {};
        data = { file_id: media.file_id || media.id || "" };
        if (!data.file_id) {
          error.value = "Select an existing sticker to resend.";
          return;
        }
      }
      if (action === "location") {
        try {
          data = coordinates(latitude.value, longitude.value);
        } catch (e) {
          error.value = e.message;
          return;
        }
      }
      if (action === "poll")
        data = { question: pollQuestion.value.trim(), options: pollOptions.value.map(option => option.trim()).filter(Boolean) };
      if (action === "contact")
        data = {
          contacts: [
            {
              name: {
                formatted_name: contactName.value,
                first_name: contactName.value,
              },
              phones: [{ phone: phone.value }],
            },
          ],
        };
    }
    error.value = "";
    notice.value = "";
    const quote = action === "reaction" || quoting.value;
    // An open thread is a locked reply on its own channel and endpoint. Without one, the server picks the reply channel
    // unless staff chose the source message.
    const locked = threads && !!channel.value && message.channel === channel.value;
    const via = locked || quote || message === pinnedSource.value ? "" : "auto";
    const intent = JSON.stringify({
      quote,
      ...(via && via !== "auto" ? { via } : {}),
      message: message.name,
      kind: action,
      data,
    });
    let storage = "relay-typed-action-" + sha256Hex(intent);
    let key = sessionStorage.getItem(storage);
    // The composer clears on Send, so the same text typed again while the first is on its way is a new message.
    if (typed && key && sendingKeys.has(key)) {
      key = null;
      storage += ":" + randomUUID();
    }
    if (!key) {
      key = randomUUID();
      sessionStorage.setItem(storage, key);
    }
    // A second Send of the same content while it is still on its way is the same send.
    if (sendingKeys.has(key)) return;
    sendingKeys.add(key);
    const request = { message: message.name, kind: action, data, request_key: key, quote: quote ? 1 : 0,
      ...(via ? { via } : {}) };
    let pending;
    if(action!=='reaction') {
      pending=pendingMessages.value.find(row=>row.name==='pending:'+key);
      if(!pending) {pending={name:'pending:'+key,contact:selected.value,scope:selected.value||businessType.value+':'+businessName.value,channel:message.channel,sender_endpoint:message.sender_endpoint,provider_context:message.provider_context,
        direction:'Outgoing',status:'Sending',content:data.text||data.caption||(data.question&&'Poll: '+data.question)||attachment.value?.filename||action,
        creation:new Date().toISOString(),_pending:true,storage};pendingMessages.value.push(pending);pending=pendingMessages.value.at(-1);}
      else pending.status='Sending';
      pending.request=request;
      pending.conversation={contact:selected.value,business_doctype:businessType.value,business_name:businessName.value,preview:pending.content};
      announceOwnSend(pending.conversation);
      quoting.value = false;
      body.value = "";
      attachment.value = null;
      kind.value = "text";
      // A send from an older message jumps to the newest one, where the sent bubble appears.
      restored.value = ""; viewPosition.value = null;
      if (!newer.value) showArrivals();
    }
    await queueSend(() => deliver(request, storage, pending, submitted))
      .finally(() => sendingKeys.delete(key));
  }
  // Sends go out one at a time in the order they were made; the composer does not wait for them.
  let sendQueue = Promise.resolve();
  function queueSend(work) {
    sending.value++;
    const next = sendQueue.then(work).catch(e => { error.value = e.message; }).finally(() => { sending.value--; });
    sendQueue = next;
    return next;
  }
  // A send that never reached the server stays on its bubble with the reason, Retry and Delete; the composer stays free.
  async function deliver(request, storage, pending, submitted) {
    let result;
    try { result = await call("relay_core.messaging.send", request, true); }
    catch(err) {if(!pending)throw err;pending.status='Unconfirmed';pending.error=err.message;return;}
    sessionStorage.setItem('relay-typed-result-'+result.action,storage);
    if(pending?.conversation)recordOwnMessages(pending.conversation,[result.message,...(result.sends||[]).map(copy=>copy.message)]);
    retireAction(result);
    if(pending) {pending.error=result.error||null;pending.action=result.action;pending.status=({Submitted:'Sent',Dispatching:'Sending',Rejected:'Failed',Uncertain:'Unconfirmed'})[result.status]||result.status;}
    // A later send that succeeds keeps the notice of an earlier one that failed.
    const outcome = result.error || (["Submitted", "Queued"].includes(result.status) ? ""
      : result.status === "Rejected" ? "Message was not sent. Use Retry or Delete on the message." : "Delivery not confirmed. Review the action before retrying.");
    if (outcome) notice.value = outcome;
    if(result.status==='Submitted')sessionStorage.removeItem(storage);
    // A send from an older page of history opens the newest page, where its bubble belongs, unless the agent
    // opened another chat meanwhile.
    if (conversationIdentity() === submitted.conversation) {
      restored.value = "";
      if (newer.value) await history();
    }
    // The sent bubble stays until the live update brings its stored message; no history read is needed.
    if(pending && result.status==='Submitted') {
      pending.persistedMessage=result.message;
      if(!result.message || rows.value.some(row=>row.name===result.message))pendingMessages.value=pendingMessages.value.filter(row=>row!==pending);
    }
  }
  // A message that was not sent: Retry resends it with its own request key, Delete hides it for good.
  function retryPending(message) {
    if (message.action) return queueSend(async () => {
      const result = await coreApi('messaging.retry', { action: message.action }, true);
      retireAction(result);
      pendingMessages.value = pendingMessages.value.filter(row => row !== message);
      await history();
      await restorePending();
    });
    if (!message.request || sendingKeys.has(message.request.request_key)) return;
    message.status = 'Sending';
    notice.value = '';
    sendingKeys.add(message.request.request_key);
    return queueSend(() => deliver(message.request, message.storage, message, { conversation: conversationIdentity() }))
      .finally(() => sendingKeys.delete(message.request.request_key));
  }
  async function deletePending(message) {
    if (message.action) {
      try { await coreApi('messaging.dismiss', { action: message.action }, true); }
      catch (e) { error.value = e.message; return; }
    } else if (message.storage) sessionStorage.removeItem(message.storage);
    pendingMessages.value = pendingMessages.value.filter(row => row !== message);
  }
  // False when the agent opened another chat during the upload; the file then belongs to no composer.
  async function uploadAttachment(file) {
    if (uploading.value) return true;
    attachment.value = null;
    if (!file) return true;
    const message = source.value, scope = windowKey();
    uploading.value = true;
    error.value = "";
    try {
      const sendForm = typeof postForm === "function" ? postForm : coreApi?.postForm;
      let uploaded;
      if (typeof File !== "undefined" && file instanceof File && typeof FormData !== "undefined" && sendForm) {
        const form = new FormData();
        form.append("message", message.name);
        form.append("filename", file.name);
        form.append("file", file, file.name);
        uploaded = await sendForm("attachments.upload", form);
      } else {
        const content = await new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result.split(",")[1]);
          reader.onerror = () => reject(Error("Could not read the attachment"));
          reader.readAsDataURL(file);
        });
        uploaded = await coreApi("attachments.upload",
          { message: message.name, filename: file.name, content_base64: content }, true);
      }
      if (windowKey() !== scope) return false;
      attachment.value = uploaded;
    } catch (e) {
      if (windowKey() !== scope) return false;
      error.value = e.message;
    } finally {
      uploading.value = false;
    }
    return true;
  }
  async function openFromLink() {
    if(location.hash.split('?')[0]!=='#/messages')return;
    const params=new URLSearchParams(location.hash.split('?')[1]||'');
    const businessDoctype=params.get('business_doctype'),business=params.get('business_name');
    if(businessDoctype&&business){
      if(businessDoctype!==businessType.value||business!==businessName.value)
        await openBusiness(businessDoctype,business,false);
      return;
    }
    const anchor=params.get('message'),contact=params.get('contact');
    if(businessName.value||(!anchor&&!contact&&selected.value))clearSelection(false);
    if(anchor && anchor!==restored.value)await focusMessage(anchor);
    else if(contact && contact!==selected.value){
      await open(contact);
      // A missing or forbidden conversation link falls back to the list.
      if([403,404].includes(loadFailed.value?.status)&&selected.value===contact){clearSelection(false);window.history.replaceState(null,"","#/messages");}
    }
  }
  onMounted(async()=>{window.addEventListener('hashchange',openFromLink);window.addEventListener('popstate',openFromLink);await openFromLink()});
  onBeforeUnmount(()=>{window.removeEventListener('hashchange',openFromLink);window.removeEventListener('popstate',openFromLink)});


  return {
    beginEmail, finishEmail, checkPending, pendingCursor, loadPending:()=>run(()=>restorePending(true)), displayRows, viewPosition, rememberPosition, newArrivals, latest,
    clearSelection, clearRecipient, loadFailed, retryOpen,
    businessType,
    businessName,
    businessContext,
    openingBusiness,
    revalidating,
    clearChatCache: chatCacheClear,
    hydrateOpen,
    openBusiness,
    attachment,
    uploadAttachment,
    newer,
    last,
    restored,
    firstUnread,
    loadNewer,
    loadOlder,
    paging,
    pagingError,
    contacts,
    starred,
    directoryMode,
    team,
    folder,
    query,
    selected,
    rows,
    before,
    more,
    source,
    quoting,
    cancelReply: () => { quoting.value = false; },
    kind,
    body,
    emoji,
    latitude,
    longitude,
    contactName,
    phone,
    pollQuestion,
    pollOptions,
    busy,
    error,
    connectionError,
    notice,
    sourceContext,
    kinds,
    previousContacts,
    nextContacts,
    channel,
    endpoint,
    channels,
    findContacts,
    openThread,
    pinnedSource,
    history,
    open,
    reply,
    selectRecipient,
    focusMessage,
    openQuote,
    send,
    sending,
    uploading,
    retryPending,
    deletePending,
    run,
  };
}
