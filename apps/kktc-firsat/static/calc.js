// Satılmayan ürünün maliyeti de hesaba girer.
function profit({ cost, qty, sold, sale, fee, ship, other }) {
  const spent = cost * qty + ship * sold + other;
  const income = sale * sold * (1 - fee / 100);
  const perSale = sale * (1 - fee / 100) - ship;
  return {
    spent, income, net: income - spent,
    // Zarar etmemek için satılması gereken adet; birim satış para bırakmıyorsa yok.
    breakEven: perSale > 0 ? Math.ceil((cost * qty + other) / perSale - 1e-9) : null,
  };
}
if (typeof module !== "undefined") module.exports = { profit };
