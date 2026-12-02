/**
 * Value-shaped secret and storage-location detection. Key-name filters miss a secret under a neutral key, so
 * display code also checks string values. This is defence in depth. The server remains the control.
 */
const VALUE_PATTERNS: RegExp[] = [
  /\b(?:s3|gs|gcs|abfss?|wasbs?):\/\//i, // object storage locations
  /[a-z][a-z0-9+.-]*:\/\/[^\s/@:]+:[^\s/@]+@/i, // credentials in a URL
  /[?&](?:x-amz-signature|x-amz-credential|x-goog-signature|sig|signature|token|access_token|sas)=/i, // presigned or token query
  /\bBearer\s+[A-Za-z0-9._~+/-]{8,}/i,
  /\b(?:AKIA|ASIA)[0-9A-Z]{16}\b/,
  /\bsk-[A-Za-z0-9_-]{16,}/,
  /\bgh[pousr]_[A-Za-z0-9]{20,}/,
  /-----BEGIN [A-Z ]*PRIVATE KEY-----/,
  /\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/, // JWT
];

export const looksLikeSecretValue = (v: string): boolean =>
  VALUE_PATTERNS.some((p) => p.test(v));
