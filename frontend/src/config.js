/**
 * Frontend configuration.
 *
 * Set NEXT_PUBLIC_API_BASE_URL at build time when the backend is ready.
 * See frontend/README.md for the full integration checklist.
 */
const rawConfiguredApiUrl = (
    process.env.NEXT_PUBLIC_API_BASE_URL || process.env.NEXT_PUBLIC_API_URL
)?.replace(/\/$/, '');
// Ignore the placeholder often left in example deployment settings.
const isExampleApiUrl = rawConfiguredApiUrl && (() => {
    try {
        return new URL(rawConfiguredApiUrl).hostname.endsWith('.example.com');
    } catch {
        return true;
    }
})();
const configuredApiUrl = isExampleApiUrl ? undefined : rawConfiguredApiUrl;
const configuredApiHost = process.env.NEXT_PUBLIC_API_HOST?.trim();

export const API_BASE_URL = configuredApiUrl ||
    (configuredApiHost ? `https://${configuredApiHost}` : 'http://localhost:8000');
export const USE_MOCK_DATA = false;
