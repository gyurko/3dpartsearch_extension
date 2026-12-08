// PartSearch service worker: toolbar button, omnibox ("3d <query>"), right-click menu,
// and header rules so the sites see their own Origin/Referer on our requests.

const PAGE = "search.html";
const open = q => chrome.tabs.create({ url: chrome.runtime.getURL(PAGE) + (q ? "?q=" + encodeURIComponent(q) : "") });

chrome.action.onClicked.addListener(() => open(""));

chrome.omnibox.setDefaultSuggestion({ description: "Search 3D model sites for: %s" });
chrome.omnibox.onInputEntered.addListener((text, disposition) => {
  const url = chrome.runtime.getURL(PAGE) + "?q=" + encodeURIComponent(text.trim());
  if (disposition === "currentTab") chrome.tabs.update({ url });
  else chrome.tabs.create({ url, active: disposition === "newForegroundTab" });
});

chrome.contextMenus.onClicked.addListener(info => {
  if (info.menuItemId === "partsearch" && info.selectionText) open(info.selectionText.trim());
});

// Requests from an extension page carry Origin: chrome-extension://…, which some site APIs reject.
const SPOOF = [
  ["api.printables.com", "https://www.printables.com"],
  ["media.printables.com", "https://www.printables.com"],
  ["makerworld.com", "https://makerworld.com"],
  ["bblmw.com", "https://makerworld.com"],
  ["thangs.com", "https://thangs.com"],
  ["grabcad.com", "https://grabcad.com"],
  ["cults3d.com", "https://cults3d.com"],
  ["myminifactory.com", "https://www.myminifactory.com"],
];

async function setup() {
  chrome.contextMenus.removeAll(() =>
    chrome.contextMenus.create({ id: "partsearch", title: "Search 3D models for “%s”", contexts: ["selection"] }));
  const rules = SPOOF.map(([domain, origin], i) => ({
    id: i + 1,
    priority: 1,
    action: {
      type: "modifyHeaders",
      requestHeaders: [
        { header: "origin", operation: "set", value: origin },
        { header: "referer", operation: "set", value: origin + "/" },
      ],
    },
    condition: {
      requestDomains: [domain],
      initiatorDomains: [chrome.runtime.id],
      resourceTypes: ["xmlhttprequest", "image", "other"],
    },
  }));
  const old = await chrome.declarativeNetRequest.getDynamicRules();
  await chrome.declarativeNetRequest.updateDynamicRules({ removeRuleIds: old.map(r => r.id), addRules: rules });
}

chrome.runtime.onInstalled.addListener(setup);
chrome.runtime.onStartup.addListener(setup);
