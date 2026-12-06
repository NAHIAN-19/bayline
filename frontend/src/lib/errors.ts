import { isApiError, type ApiError, type FieldErrors } from '@/api/errors';

export interface ErrorView {
  title: string;
  message: string;
  /** Show the request id so an operator can quote it (only for unexpected failures). */
  showRequestId: boolean;
  requestId: string | null;
}

function modeSuffix(e: ApiError): string {
  const mode = e.extra.mode;
  return typeof mode === 'string' ? ` (the junction is in ${mode.replace('_', ' ')} mode)` : '';
}

/** Turn any thrown value into safe, plain-English text. Switches on `code`, never on the server's `message`. */
export function describeError(error: unknown): ErrorView {
  if (!isApiError(error)) {
    return {
      title: 'Something went wrong',
      message: 'An unexpected error occurred. Please try again.',
      showRequestId: false,
      requestId: null,
    };
  }
  const base = { requestId: error.requestId, showRequestId: false };
  switch (error.code) {
    case 'NETWORK_ERROR':
      return { ...base, title: 'Server unreachable', message: 'Could not reach the Bayline server. Check your connection; nothing was changed.' };
    case 'VALIDATION_ERROR':
      return { ...base, title: 'Check the highlighted fields', message: 'The server rejected some of the values you entered.' };
    case 'UNAUTHENTICATED':
    case 'SESSION_EXPIRED':
    case 'SESSION_REVOKED':
    case 'session_revoked':
      return { ...base, title: 'Signed out', message: 'Your session has ended. Please sign in again.' };
    case 'INVALID_CREDENTIALS':
      return { ...base, title: 'Sign-in failed', message: 'Incorrect email or password.' };
    case 'FORBIDDEN':
      return { ...base, title: 'Not allowed', message: 'Your role does not allow this action. Ask an administrator if you need access.' };
    case 'NOT_FOUND':
      return { ...base, title: 'Not found', message: 'That item no longer exists.' };
    case 'CANNOT_MODIFY_SELF':
      return {
        ...base,
        title: 'Not on your own account',
        message:
          'You cannot change your own role, status or password here, so the last administrator cannot lock themselves out. Ask another administrator, or use the Account page to change your password.',
      };
    case 'TRANSITION_IN_PROGRESS':
      return {
        ...base,
        title: 'Clearance already under way',
        message:
          'The junction is already switching toward another direction (YELLOW, then ALL RED, then GREEN). Wait for it to finish, then request again.',
      };
    case 'COMMAND_NOT_ALLOWED':
      return {
        ...base,
        title: 'Command not allowed now',
        message: `The junction's current mode does not accept this request${modeSuffix(error)}. EMERGENCY, DEGRADED and FAIL_SAFE take priority over manual requests.`,
      };
    case 'IDEMPOTENCY_KEY_REUSED':
      return {
        ...base,
        title: 'Request key already used',
        message: 'That request key was already used for a different request. Nothing was changed; press the button again to send a fresh request.',
      };
    case 'EVENT_ID_CONFLICT':
      return { ...base, title: 'Event id conflict', message: 'That event id was already used for a different junction. Generate a new event id.' };
    case 'RATE_LIMITED': {
      const wait = error.retryAfter;
      return {
        ...base,
        title: 'Too many requests',
        message: wait != null ? `Slow down. You can try again in ${wait} s.` : 'Slow down and try again shortly.',
      };
    }
    case 'JUNCTION_BUSY':
      return { ...base, title: 'Junction busy', message: 'The junction is handling another change. Nothing was changed; it is safe to retry.' };
    case 'SERVICE_UNAVAILABLE':
      return { ...base, title: 'Service unavailable', message: 'The server could not reach its database. Nothing was changed; retry in a moment.' };
    default:
      return {
        title: 'Unexpected error',
        message: 'The server reported an unexpected problem. If it keeps happening, quote the reference below.',
        showRequestId: true,
        requestId: error.requestId,
      };
  }
}

/** Server-side field errors (`error.fields`) from any thrown value; empty when there are none. */
export function fieldErrors(error: unknown): FieldErrors {
  return isApiError(error) ? error.fields : {};
}
