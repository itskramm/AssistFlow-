export function isAuthenticationFailure(error) {
  return (
    (typeof error?.code === 'string' && error.code.startsWith('auth/')) ||
    error?.status === 401 ||
    error?.status === 403
  );
}
