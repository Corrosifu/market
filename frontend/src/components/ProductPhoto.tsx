import { useState } from "react";
import type { ProductImage } from "../api/catalog";
import { Thumbnail } from "./Visuals";

type Props = { seed: string; title: string; image?: ProductImage };

export function ProductPhoto({ seed, title, image }: Props) {
  return image?.url.startsWith("/images/") && image.url.endsWith(".webp")
    ? <Photo key={image.url} seed={seed} title={title} image={image} />
    : <Thumbnail seed={seed} label={title} />;
}

function Photo({ seed, title, image }: Props & { image: ProductImage }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <Thumbnail seed={seed} label={title} />;
  return <img className="thumbnail product-photo" src={image.url} alt={title}
    width={image.width} height={image.height} loading="lazy" decoding="async"
    onError={() => setFailed(true)} />;
}
