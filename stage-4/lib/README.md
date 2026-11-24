# Vendored Napster Web SDK

`napster-sdk.js` is the standalone build of Napster's official browser Web
SDK, served by this service at the same-origin path `/lib/napster-sdk.js` so
the relay-call page makes **no cross-origin script request** (preserving the
service's same-origin network rule).

- Package: `@touchcastllc/napster-companion-api` (Napster API Web SDK)
- Version channel: `@2`
- Source URL:
  `https://cdn.jsdelivr.net/npm/@touchcastllc/napster-companion-api@2/lib/index.standalone.js`
- Global object it installs: `window.napsterCompanionApiSDK`
- Docs: https://developers.napster.com/docs/sdks/web-sdk/overview

It is a vendored, unmodified third-party dependency copied into this
repository so the page can load it same-origin. Regenerate by replacing this
file with the latest `index.standalone.js` from the npm package above.
