import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "./api";

// Shared, so that the chat store can update it when a stream ends.
export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // A clear answer from the API (such as 404) won't change by asking again.
      retry: (count, error) => {
        const status = error instanceof ApiError ? error.status : 0;
        return count < 2 && (status === 0 || status >= 500);
      },
    },
  },
});

export const keys = {
  conversations: ["conversations"] as const,
  conversation: (id: string) => ["conversation", id] as const,
  uploads: (id: string) => ["uploads", id] as const,
  file: (id: string, documentId: string) => ["file", id, documentId] as const,
  source: (id: string, chunkId: string) => ["source", id, chunkId] as const,
};
