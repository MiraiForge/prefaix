export default {
  worker: {
    name: "prefaix-site",
    compatibilityDate: "2026-12-31",
    domains: ["prefaix.dev", "www.prefaix.dev"],
    workersDev: false,
    previewUrls: false,
    assets: {
      htmlHandling: "auto-trailing-slash",
      notFoundHandling: "none",
    },
  },
};
