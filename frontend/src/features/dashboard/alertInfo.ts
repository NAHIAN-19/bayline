export interface AlertInfo {
  title: string;
  explanation: string;
  action: string;
  severity: number;
  /** What the alert's `since` timestamp means. QUEUE_HOLD sends the moment the hold ENDS. */
  timeLabel?: 'Since' | 'Until';
}

const INFO: Record<string, AlertInfo> = {
  FAIL_SAFE: {
    title: 'FAIL-SAFE: every signal is forced RED',
    explanation: 'The system hit a fault it cannot recover from safely, so it holds all directions at RED. Nothing will turn green by itself.',
    action:
      'Check the signal controller and the junction on site. Once the controller is ONLINE and confirms ALL RED, press "Return to automatic" in the Control tab.',
    severity: 0,
  },
  CONTROLLER_OFFLINE: {
    title: 'Controller offline',
    explanation: 'The signal controller has stopped answering, so the real state of the lights is unknown.',
    action: 'Restore the controller connection. The junction stays all red until a person returns it to automatic.',
    severity: 1,
  },
  DEGRADED: {
    title: 'Degraded: controller fault',
    explanation: 'The controller refused, missed or contradicted a command. The engine is steering back to ALL RED and will retry up to twice.',
    action: 'Watch for it to recover. If it escalates to FAIL-SAFE, follow that guidance. Inspect the controller.',
    severity: 2,
  },
  ACK_OVERDUE: {
    title: 'Controller acknowledgement overdue',
    explanation: 'A command was sent but the controller has not confirmed it before its deadline.',
    action: 'Check the controller link. Do not resend; the engine retries automatically and escalates safely.',
    severity: 3,
  },
  DESIRED_ACTUAL_MISMATCH: {
    title: 'Controller shows a different signal',
    explanation: 'The controller confirmed something other than what the engine commanded.',
    action: 'Treat the Actual signals as the truth on the road and inspect the controller.',
    severity: 4,
  },
  QUEUE_HOLD: {
    title: 'Queue hold: ghost-vehicle expiry paused',
    explanation:
      'An operator paused the sweep that drops vehicles reported present for too long, so a real queue (accident, roadworks) is kept. Signals are not affected.',
    action: 'Release the hold in the Control tab once the incident is over. It also ends by itself.',
    severity: 5,
    timeLabel: 'Until',
  },
};

export function alertInfo(code: string): AlertInfo {
  return (
    INFO[code] ?? {
      title: code,
      explanation: 'The server reported an alert this console does not recognise.',
      action: 'Check the audit log for details.',
      severity: 9,
    }
  );
}
