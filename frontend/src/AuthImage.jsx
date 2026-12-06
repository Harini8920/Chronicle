import React, { useEffect, useState } from "react";

/** <img> for endpoints that need the bearer token (assets, thumbnails, logos). */
export default function AuthImage({ src, token, API = "", alt = "", className = "", version = 0 }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    let objectUrl = "";
    setFailed(false);
    setUrl("");
    if (!src) return undefined;
    fetch(API + src, { headers: { Authorization: `Bearer ${token}` } })
      .then(response => {
        if (!response.ok) throw new Error("preview unavailable");
        return response.blob();
      })
      .then(blob => {
        if (!alive) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [src, token, version]);

  if (failed) return <div className={`img-fallback ${className}`}>No preview</div>;
  if (!url) return <div className={`img-loading ${className}`} />;
  return <img className={className} src={url} alt={alt} />;
}
