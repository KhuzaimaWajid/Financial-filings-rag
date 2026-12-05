// Minimal typing for the one Vite variable we read, so type-checking needs no Vite types.
interface ImportMetaEnv {
  readonly VITE_API_BASE?: string;
}
interface ImportMeta {
  readonly env: ImportMetaEnv;
}

// Side-effect import of a stylesheet (Vite bundles it); newer TypeScript versions want a declaration.
declare module "*.css";
