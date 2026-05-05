"use client";

import { useEffect, useRef, useState } from "react";

interface StreamingTextProps {
  text: string;
  speed?: number; // 每个字符间隔（ms）
}

export function StreamingText({ text, speed = 12 }: StreamingTextProps) {
  const [displayed, setDisplayed] = useState("");
  const indexRef = useRef(0);
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!text) {
      setDisplayed("");
      indexRef.current = 0;
      return;
    }

    let cancelled = false;

    function type() {
      if (cancelled) return;

      if (indexRef.current < text.length) {
        setDisplayed((prev) => prev + text[indexRef.current]);
        indexRef.current += 1;
        setTimeout(type, speed);
      }
    }

    type();

    return () => {
      cancelled = true;
    };
  }, [text, speed]);

  useEffect(() => {
    containerRef.current?.scrollTo({
      top: containerRef.current.scrollHeight,
      behavior: "smooth",
    });
  }, [displayed]);

  return (
    <div ref={containerRef} className="relative whitespace-pre-wrap text-slate-800">
      {displayed}
      <span className="ml-1 inline-block w-[6px] animate-pulse bg-slate-400">&nbsp;</span>
    </div>
  );
}
