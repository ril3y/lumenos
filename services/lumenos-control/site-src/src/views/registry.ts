// The view registry: one entry per view. Nav sections and their tabs (which view each hash shows)
// live in shell/routes.ts. To add or port a view, give it a folder views/<id>/ exporting one
// component that renders <ViewSection> as its root.
import { HomeView } from './home/HomeView';
import { MirrorView } from './mirror/MirrorView';
import { FaceView } from './face/FaceView';
import { AgentsView } from './agents/AgentsView';
import { SchedulesView } from './schedules/SchedulesView';
import { MotionView } from './motion/MotionView';
import { UpdatesView } from './updates/UpdatesView';
import { ServicesView } from './services/ServicesView';
import { PrivacyView } from './privacy/PrivacyView';
import { SshView } from './ssh/SshView';
import { NetworksView } from './networks/NetworksView';
import { VoiceView } from './voice/VoiceView';
import { AppsView } from './apps/AppsView';
import { ConnectView } from './connect/ConnectView';
import { LookInView } from './camera/LookInView';
import type { ViewDefinition } from './types';

export const VIEWS: readonly ViewDefinition[] = [
  { id: 'home', label: 'Home', Component: HomeView },
  { id: 'mirror', label: 'Mirror', Component: MirrorView },
  { id: 'face', label: 'Face', Component: FaceView },
  { id: 'agents', label: 'Agents', Component: AgentsView },
  { id: 'schedules', label: 'Schedules', Component: SchedulesView },
  { id: 'motion', label: 'Motion', Component: MotionView },
  { id: 'updates', label: 'Updates', Component: UpdatesView },
  { id: 'services', label: 'Services', Component: ServicesView },
  { id: 'privacy', label: 'Camera & microphone', Component: PrivacyView },
  { id: 'ssh', label: 'SSH access', Component: SshView },
  { id: 'networks', label: 'Allowed networks', Component: NetworksView },
  { id: 'voice', label: 'Voice', Component: VoiceView },
  { id: 'apps', label: 'Apps', Component: AppsView },
  { id: 'connect', label: 'Connect', Component: ConnectView },
  { id: 'camera', label: 'Look in', Component: LookInView },
];
