// Kiboto: stands in for the package "lfa-ponyfill", which fetches fonts from Google Fonts. Kiboto
// starts JASSUB with queryFonts: false, so this is never called; if it were, it would find nothing:
// fonts come only from the film itself and the fallback font kept beside JASSUB.
export async function queryRemoteFonts() {
  return [];
}
