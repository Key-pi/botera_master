import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { ApiError } from "./api/client";
import { App } from "./App";
import { detectPlatform } from "./platform";
import { refreshLook, watchPageColor } from "./shared/appearance";
import "./styles.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      // Client errors (4xx) are answers, not network trouble: do not retry them.
      retry: (failures, error) => !(error instanceof ApiError && error.status < 500) && failures < 2,
    },
  },
});

const platform = detectPlatform();
// Telegram's theme colors arrive as CSS variables; the scheme picks the status colors and
// how the partner's own color is adjusted to stay readable.
watchPageColor((color) => platform.setPageColor(color));
platform.watchColorScheme((scheme) => {
  document.documentElement.dataset.scheme = scheme;
  refreshLook();
});

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <App platform={platform} />
    </QueryClientProvider>
  </StrictMode>,
);
