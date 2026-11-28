export function localizeNetworkError(message: string, translate: () => string): string {
  const normalizedMessage = message.trim().toLowerCase();
  if (
    normalizedMessage === "failed to fetch"
    || normalizedMessage === "load failed"
    || normalizedMessage === "networkerror when attempting to fetch resource."
  ) {
    return translate();
  }
  return message;
}
