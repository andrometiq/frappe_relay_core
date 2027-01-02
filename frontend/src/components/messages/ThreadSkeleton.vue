<script setup>
defineProps({ label: { type: String, default: 'Loading messages…' } })
</script>
<template>
  <div class="thread-skeleton" role="status" :aria-label="label">
    <span class="sr-only">{{ label }}</span>
    <div class="thread-skeleton-row is-in" aria-hidden="true">
      <span class="thread-skeleton-avatar" />
      <div class="thread-skeleton-bubble" style="width:min(260px, 66%)">
        <i style="width:72%" />
        <i style="width:94%" />
      </div>
    </div>
    <div class="thread-skeleton-row is-out" aria-hidden="true">
      <div class="thread-skeleton-bubble" style="width:min(210px, 54%)">
        <i style="width:86%" />
      </div>
    </div>
    <div class="thread-skeleton-row is-in" aria-hidden="true">
      <span class="thread-skeleton-avatar" />
      <div class="thread-skeleton-bubble" style="width:min(290px, 72%)">
        <i style="width:90%" />
        <i style="width:60%" />
      </div>
    </div>
    <div class="thread-skeleton-row is-out" aria-hidden="true">
      <div class="thread-skeleton-bubble" style="width:min(176px, 46%)">
        <i style="width:78%" />
      </div>
    </div>
  </div>
</template>
<style scoped>
.thread-skeleton {
  flex: 1;
  display: flex;
  flex-direction: column;
  justify-content: flex-end;
  gap: 14px;
  min-width: 0;
  min-height: 0;
  padding: 20px 18px 22px;
  background: var(--relay-chat);
  overflow: hidden;
}
.thread-skeleton-row {
  display: flex;
  align-items: flex-end;
  gap: 8px;
}
.thread-skeleton-row.is-out {
  justify-content: flex-end;
}
.thread-skeleton-avatar {
  flex: none;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: linear-gradient(90deg, var(--surface-gray-2), var(--surface-gray-3), var(--surface-gray-2));
  background-size: 220% 100%;
  animation: thread-skeleton-shimmer 1.35s ease-in-out infinite;
}
.thread-skeleton-bubble {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--relay-radius-lg, 12px);
  border: 1px solid var(--relay-bubble-in-border, var(--relay-stroke));
  background: var(--relay-bubble-in-bg, var(--surface-gray-2));
}
.thread-skeleton-row.is-in .thread-skeleton-bubble {
  border-bottom-left-radius: 4px;
}
.thread-skeleton-row.is-out .thread-skeleton-bubble {
  border-color: color-mix(in srgb, var(--relay-accent, #3b5bdb) 18%, transparent);
  background: color-mix(in srgb, var(--relay-accent-soft, #eef2ff) 78%, var(--relay-layer, #fff));
  border-bottom-right-radius: 4px;
}
.thread-skeleton-bubble i {
  display: block;
  height: 10px;
  border-radius: 5px;
  background: linear-gradient(90deg, var(--surface-gray-2), var(--surface-gray-3), var(--surface-gray-2));
  background-size: 220% 100%;
  animation: thread-skeleton-shimmer 1.35s ease-in-out infinite;
}
.thread-skeleton-row.is-out .thread-skeleton-bubble i {
  background: linear-gradient(
    90deg,
    color-mix(in srgb, var(--relay-accent, #3b5bdb) 14%, transparent),
    color-mix(in srgb, var(--relay-accent, #3b5bdb) 26%, transparent),
    color-mix(in srgb, var(--relay-accent, #3b5bdb) 14%, transparent)
  );
  background-size: 220% 100%;
}
@keyframes thread-skeleton-shimmer {
  from { background-position: 100% 0; }
  to { background-position: -100% 0; }
}
@media (prefers-reduced-motion: reduce) {
  .thread-skeleton-avatar,
  .thread-skeleton-bubble i {
    animation: none;
  }
}
</style>
