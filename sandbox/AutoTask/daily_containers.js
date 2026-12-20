// WoWS Autopilot · 13699633 · appended to the locally installed barge module.
// The existing Gameface controls own the action and animation. Never simulate
// a click, change the manual type preference, or access inventory controls.
;(() => {
  'use strict';
  const now = () => Date.now() / 1000;
  const loaded = now();
  const channel = 'autotask.selection';
  // The host allows 35 s to enter. It publishes no action during an
  // animation. Allow the final heartbeat to arrive even on a cold load.
  let ended = false, entity, visit, stopAt = loaded + 35 + 2, discoveryDelay = 250;
  let pending = '', sent = -1, target = 0, kind = 0, reset = 0;
  const cancel = () => { ended = true; };
  async function find() {
    // In this build a named mods_DataComponent is not indexed by the
    // Gameface RPC. Resolve it once, using bounded pages of UI entities.
    const cc = COMPONENT_NAME_TO_ID.mods_DataComponent;
    for (let start = 0; start < 256 && !ended; start += 32) {
      const ids = await dh.getCollection(cc, {start, limit:32});
      if (!ids || ids.length > 32) return;
      for (let i=0; i<ids.length; i+=8) {
        const part = ids.slice(i,i+8);
        const items = await Promise.all(part.map(id => dh.getComponent(id,cc)));
        const index = items.findIndex(row => row && row.id === channel);
        if (index !== -1) return part[index];
      }
      if (ids.length < 32) break;
    }
  }
  function accept(d) {
    const t = now();
    if (!d || !d.dailyOp || !Number.isFinite(d.dailyUntil) ||
        t > d.dailyUntil || d.dailyUntil-t > 2 || !Number.isFinite(d.dailyIssued) ||
        t < d.dailyIssued || t-d.dailyIssued > 40) {
      pending = '';
      return;
    }
    if (typeof d.dailyVisit !== 'string' || !/^[0-9a-f]{24}$/.test(d.dailyVisit) ||
        !Number.isInteger(d.dailyKind) || d.dailyKind < 1 || d.dailyKind > 4 ||
        !Number.isInteger(d.dailyExpected) || !Number.isInteger(d.dailyTarget) ||
        d.dailyExpected < 0 || d.dailyExpected > d.dailyTarget || d.dailyTarget > 3 ||
        d.dailyTarget < 1 || !Number.isFinite(d.dailyReset) || d.dailyReset <= t) return cancel();
    if (!visit) {
      visit = d.dailyVisit;
      target = d.dailyTarget;
      kind = d.dailyKind;
      reset = d.dailyReset;
      stopAt = loaded + 195;
    }
    if (visit !== d.dailyVisit || target !== d.dailyTarget || kind !== d.dailyKind ||
        reset !== d.dailyReset) return cancel();
    if (d.dailyOp === 'enter') return;
    // A new instance of the page must never replay an outstanding action.
    if (d.dailyIssued < loaded) return cancel();
    const back = d.dailyOp === 'back';
    if ((!back && d.dailyOp !== 'claim') || back !== (d.dailyExpected === target)) return cancel();
    const cfg = context.dailyLootboxesConfig;
    const state = store.getState();
    const app = state.app;
    const stock = context.lootboxStorageComponent;
    if (cfg.maxBought !== 3 || cfg.prices.length !== 3 ||
        !(0 < cfg.prices[0] && cfg.prices[0] < cfg.prices[1] && cfg.prices[1] < cfg.prices[2]) ||
        stock.dropAt !== reset || !(stock.lootExp >= cfg.prices[target-1])) return cancel();
    if (!back && sent === d.dailyExpected) return;
    if (sent >= 0 && d.dailyExpected !== sent+1) return cancel();
    if (state.modals.modals.length !== 0 || app.isStartedOpening || document.hidden) return cancel();
    if (app.isFetching || stock.boughtToday !== d.dailyExpected ||
        app.lootboxStorageComponent.boughtToday !== d.dailyExpected ||
        context.lootboxAnimationState.activeAnimation !== false ||
        context.lootboxAnimationState.lootboxOpened !== false ||
        app.lootboxAnimationState.activeAnimation !== false) {
      pending = '';
      return;
    }
    // Require consecutive idle observations, not a guessed animation length.
    const key = d.dailyOp + '/' + d.dailyExpected + '/' + d.dailyIssued;
    if (pending !== key) { pending = key; return; }
    pending = '';
    if (back) {
      cancel();
      goToPort();
    } else {
      sent = d.dailyExpected;
      buyDailyLootbox(kind);
    }
  }
  async function poll() {
    if (ended || now() > stopAt) return;
    try {
      if (entity === undefined) entity = await find();
      if (ended || now() > stopAt) return;
      if (entity === undefined) {
        // The first collection may predate registration of the UI entity.
        // Retry discovery only. Never rebind or retry an issued request.
        setTimeout(poll,discoveryDelay);
        discoveryDelay = Math.min(3000, discoveryDelay * 2);
        return;
      }
      const data = await dh.getComponent(entity,COMPONENT_NAME_TO_ID.mods_DataComponent);
      if (ended || !data || data.id !== channel || now() > stopAt) return;
      accept(data.data);
    } catch (_) { return cancel(); }
    if (!ended) setTimeout(poll,visit ? 200 : 650);
  }
  try {
    for (const event of ['mousedown','keydown','pagehide']) window.addEventListener(event,cancel,true);
    engine.whenReady.then(poll).catch(cancel);
  } catch (_) { cancel(); }
})();
