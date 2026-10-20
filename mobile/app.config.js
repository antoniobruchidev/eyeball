// google-services.json stays out of git (the repo goes public). EAS builds get it
// as the GOOGLE_SERVICES_JSON file variable; a local build uses the gitignored copy.
const fs = require('fs');

module.exports = ({ config }) => {
  const file =
    process.env.GOOGLE_SERVICES_JSON ??
    (fs.existsSync('./google-services.json') ? './google-services.json' : undefined);
  return file ? { ...config, android: { ...config.android, googleServicesFile: file } } : config;
};
