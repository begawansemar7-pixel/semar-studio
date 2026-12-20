// Default backend address for a hosted copy of this page.
// Leave unset when the page is served by the SEMAR server itself.
if (location.hostname.endsWith(".workers.dev") || location.hostname.endsWith(".pages.dev")) {
  window.SEMAR_DEFAULT_SERVER = "https://animated-skill-formation-buzz.trycloudflare.com";
}
