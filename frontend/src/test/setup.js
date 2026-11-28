// Adds the DOM matchers (toBeInTheDocument, toHaveAttribute, ...) to Vitest's
// expect; the /vitest entry point registers them on Vitest, not on Jest.
import '@testing-library/jest-dom/vitest';
