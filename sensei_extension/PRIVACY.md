# Sensei Browser Extension — Privacy Policy

Last updated: 2026-12-27

Sensei — browser limb is the Chrome extension for the Master AI local-first agent stack. Its single purpose is to let you ask Sensei to read or act on the browser page you are viewing. It runs in your browser and talks to the Master AI backend and Sensei bridge that you run on your own machine. The extension author does not operate a server that receives your data.

## What the extension accesses

- **The page you ask Sensei to act on**: page URL/title, visible page content, the interactive-element map (labels and CSS selectors), and screenshots when a task requests them. A content script is present on pages so Sensei can read or act when you invoke it; the manifest declares `<all_urls>` host permission because you may choose any site.
- **Browser tabs and tab groups**, to route an action to the right tab and restore the working tab.
- **Chrome extension storage**, for your settings (mode, approved sites, extension token) on your machine.
- **The Debugger API**, only while executing a browser-automation action you requested (for example, sending input or reading the DOM). It is not used for background monitoring.
- **Native messaging**, to communicate with the local Master AI native host installed on your machine.
- **The Sensei side panel and context menu**, for opening the panel and invoking actions.

## Where data goes

- Page context and action results go to the **local** Master AI backend (default `http://127.0.0.1:8080`) and the local Sensei bridge (default `http://127.0.0.1:8791`).
- If you configure cloud AI provider keys in Master AI and explicitly choose a cloud route (for example `fast:` or `deep:`), the local backend may send the prompt and page context to the provider you configured. That provider's own privacy policy applies.
- The options page loads IBM Plex fonts from Google Fonts (`fonts.googleapis.com`), which shares your IP address and user agent with Google. No other third-party analytics or telemetry is built into the extension.
- The extension does not send data to the extension author, an advertising network, or a data broker.

## What the extension does not do

- It does not sell or share personal data for advertising or creditworthiness.
- It does not include third-party analytics or telemetry.
- It does not collect your browsing history in the background.
- It does not read a page until you invoke Sensei on it.
- It does not upload local files unless you ask for a workflow that sends them.
- It does not use data for any purpose unrelated to its single purpose above.

## Storage and retention

Settings and the extension token are stored in Chrome extension storage on your machine. Master AI keeps chat history, audit logs, and configuration in local files under your home directory (for example `~/.master_ai_*` and `~/.master_ai_chats`). You can clear the extension's data in Chrome and delete those local files at any time. Data sent to a configured cloud provider is governed by that provider's retention policy.

## Permissions explained

- `activeTab`, `tabs`, `tabGroups`, `sidePanel`, `contextMenus`, `alarms`, `scripting`, `storage`, `debugger`, `nativeMessaging` — needed for the side panel, page reading/acting, tab routing, saved settings, and the local native bridge.
- `host_permissions: <all_urls>` and the content script on all pages — needed because the user chooses which page Sensei should act on.
- The `debugger` permission is used only during an action you requested; it is the mechanism for browser automation.

## Limited Use

The extension's use of information is limited to providing its single purpose: letting the user ask Sensei to read or act on the current browser page. It does not use or transfer information for advertising, creditworthiness, or sale.

## Contact

Questions or privacy requests: open an issue at
https://github.com/ebey317/master-ai-cli/issues
