// Keeps one malformed block from taking down the app frame or the page: it falls back to the
// same quiet placeholder as an unknown block type.
import { Component, type ReactNode } from 'react';
import { UnavailableBlock } from './UnavailableBlock';

export class BlockBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    return this.state.failed ? <UnavailableBlock /> : this.props.children;
  }
}
