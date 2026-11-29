// Files Vite imports that are not JavaScript: the type check only needs to know they exist.
declare module '*?raw' {
  const content: string;
  export default content;
}
declare module '*.css';

declare module 'virtual:mgmt-shell' {
  const html: string;
  export default html;
}
declare module 'virtual:mgmt-section/*' {
  const html: string;
  export default html;
}
