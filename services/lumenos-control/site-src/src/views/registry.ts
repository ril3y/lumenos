// The view registry: one entry per hash route, in rail order. To add or port a view, give it a
// folder views/<id>/ exporting one component that renders <ViewSection> as its root.
import { HomeView } from './home/HomeView';
import { DisplayView } from './display/DisplayView';
import { FaceView } from './face/FaceView';
import { AgentsView } from './agents/AgentsView';
import { SchedulesView } from './schedules/SchedulesView';
import { MotionView } from './motion/MotionView';
import { UpdatesView } from './updates/UpdatesView';
import { ServicesView } from './services/ServicesView';
import { PrivacyView } from './privacy/PrivacyView';
import { SshView } from './ssh/SshView';
import { VoiceView } from './voice/VoiceView';
import { AppsView } from './apps/AppsView';
import { ConnectView } from './connect/ConnectView';
import type { ViewDefinition } from './types';

export const VIEWS: readonly ViewDefinition[] = [
  { id: 'home', label: 'Home', icon: 'home', Component: HomeView },
  { id: 'display', label: 'Display', icon: 'display', Component: DisplayView },
  { id: 'face', label: 'Face', icon: 'face', Component: FaceView },
  { id: 'agents', label: 'Agents', icon: 'key', Component: AgentsView },
  { id: 'schedules', label: 'Schedules', icon: 'clock', Component: SchedulesView },
  { id: 'motion', label: 'Motion', icon: 'motion', Component: MotionView },
  { id: 'updates', label: 'Updates', icon: 'updates', Component: UpdatesView },
  { id: 'services', label: 'Services', icon: 'services', Component: ServicesView },
  { id: 'privacy', label: 'Camera & microphone', icon: 'camera', Component: PrivacyView },
  { id: 'ssh', label: 'SSH access', icon: 'key', Component: SshView },
  { id: 'voice', label: 'Voice', icon: 'mic', Component: VoiceView },
  { id: 'apps', label: 'Apps', icon: 'apps', Component: AppsView },
  { id: 'connect', label: 'Connect', icon: 'link', Component: ConnectView },
];
