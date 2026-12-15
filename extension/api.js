/* AlphaExt — tiny cross-browser wrapper over WebExtension APIs.
 *
 * Chrome (MV3): `chrome.*` APIs return promises when no callback is given.
 * Firefox:      `browser.*` APIs return promises natively.
 * This loads first in every context (content scripts, background) and exposes
 * one promise-based surface: AlphaExt.storageGet/Set, tabs*, runtimeSendMessage.
 * It also absorbs "no receiver" rejections from tabs.sendMessage.
 */
(() => {
  const api = globalThis.browser ?? globalThis.chrome;
  if (!api) return;

  function callAsync(fn, thisArg, args) {
    try {
      const result = fn.apply(thisArg, args);
      if (result && typeof result.then === "function") return result;
      return Promise.resolve(result);
    } catch (err) {
      return Promise.reject(err);
    }
  }

  globalThis.AlphaExt = {
    storageGet(keys) {
      return callAsync(api.storage.local.get, api.storage.local, [keys]);
    },
    storageSet(items) {
      return callAsync(api.storage.local.set, api.storage.local, [items]);
    },
    tabsQuery(query) {
      return callAsync(api.tabs.query, api.tabs, [query]);
    },
    tabsCreate(props) {
      return callAsync(api.tabs.create, api.tabs, [props]);
    },
    tabsUpdate(id, props) {
      return callAsync(api.tabs.update, api.tabs, [id, props]);
    },
    tabsSendMessage(id, message) {
      // No content script (yet) in that tab -> rejection is expected; swallow
      // it into `undefined` so callers can simply await/catch either way.
      return callAsync(api.tabs.sendMessage, api.tabs, [id, message]).catch(() => undefined);
    },
    runtimeSendMessage(message) {
      return callAsync(api.runtime.sendMessage, api.runtime, [message]).catch(() => undefined);
    },
    onMessageAdd(listener) {
      api.runtime.onMessage.addListener(listener);
    },
    onTabUpdatedAdd(listener) {
      api.tabs.onUpdated.addListener(listener);
    },
    onTabUpdatedRemove(listener) {
      api.tabs.onUpdated.removeListener(listener);
    },
    alarmsCreate(name, periodMinutes) {
      return callAsync(api.alarms.create, api.alarms, [name, { periodInMinutes }]).catch(() => undefined);
    },
    onAlarmAdd(listener) {
      api.alarms.onAlarm.addListener(listener);
    },
  };
})();
