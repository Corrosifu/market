import type { ProductPrice } from "../api/catalog";
import { formatAmount, formatDate } from "../api/format";

/** Prix effectif ; avec remise : ancien prix barré, pourcentage et date de fin. */
export function Price({ price, className = "amount" }: { price: ProductPrice | null; className?: string }) {
  if (!price) return <span className={className}>Prix indisponible</span>;
  const discount = price.discount_percent;
  if (discount == null || !price.list_amount) return <span className={className}>{formatAmount(price.amount)}</span>;
  return <span className="price-deal">
    <span className={className}>{formatAmount(price.amount)}</span>
    <del className="price-list"><span className="visually-hidden">Prix avant remise : </span>{formatAmount(price.list_amount)}</del>
    <span className="badge deal-badge">−{discount} %</span>
    {price.promotion_ends_at && <span className="muted deal-ends">jusqu’au {formatDate(price.promotion_ends_at)}</span>}
  </span>;
}
