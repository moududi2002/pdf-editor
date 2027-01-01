"use client";
import dynamic from "next/dynamic";

// Canvas, PDF.js and Konva only exist in the browser.
const App = dynamic(() => import("@/components/App"), { ssr: false, loading: () => <p className="p-8 text-slate">Opening the editor…</p> });

export default function Page() {
  return <App />;
}
