export function localizeNetworkError(
  message: string,
  translate: () => string,
  translateNoAuthorizedModel: () => string = () => message,
): string {
  const normalizedMessage = message.trim().toLowerCase();
  if (normalizedMessage === "no authorized model is available") {
    return translateNoAuthorizedModel();
  }
  if (
    normalizedMessage === "failed to fetch"
    || normalizedMessage === "load failed"
    || normalizedMessage === "networkerror when attempting to fetch resource."
  ) {
    return translate();
  }
  return message;
}
