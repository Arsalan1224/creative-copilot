"use client";

import { Component, type ReactNode } from "react";

type Props = { children: ReactNode; onReset?: () => void };

/** A bug in one part of the screen must not take the rest with it. */
export class ErrorBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError() {
    return { failed: true };
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div role="alert" className="m-auto max-w-sm p-6 text-center text-sm text-soft">
        <p>Something went wrong in this part of the page.</p>
        <button
          className="mt-2 text-accent underline"
          onClick={() => {
            this.props.onReset?.();
            this.setState({ failed: false });
          }}
        >
          Try again
        </button>
      </div>
    );
  }
}
