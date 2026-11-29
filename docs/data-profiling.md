# Data profiling: Olist

What we found in the data before writing the semantic layer, and the decision taken for each finding. Profiled on 2026-11-29 against the `data-olist-v1` dataset. The business definitions were approved by the owner on the same day.

## Findings

| # | Finding | Numbers | Decision |
|---|---|---|---|
| 1 | Orders have 8 statuses | 96,478 `delivered`; 1,107 `shipped`; 625 `canceled`; 609 `unavailable`; 314 `invoiced`; 301 `processing`; 5 `created`; 2 `approved` | A sale is a **delivered** order. |
| 2 | "Sales" can mean three different amounts | Delivered orders: products only **13.2 M**; products plus freight **15.4 M**; amount paid **15.4 M**, which differs from products plus freight in 299 orders (vouchers, installments) | Revenue is the **sum of `order_items.price`**, without freight. Payments are per order and cannot be split by product or category. |
| 3 | A month name alone is ambiguous | October 2016: 324 orders; October 2017: thousands; October 2018: 4 | A month without a year means the **latest one before the reference date**. |
| 4 | The edges of the data are almost empty | Few orders from September 2016 to January 2017 and in September and October 2018; **none in November 2016**. Purchases run from 2016-09-04 to 2018-10-17 | `reference_date` is **2018-08-31**, the last month with real volume. "Last month" means August 2018. |
| 5 | `customer_id` is not a customer | Olist creates a new `customer_id` per order: 99,441 ids for 96,096 real people. Only 2,997 people bought more than once | Customers are counted with **`customer_unique_id`**. |
| 6 | There is no quantity column | Each unit is one row of `order_items`; 7,088 orders have the same product more than once | **One row of `order_items` is one unit.** |
| 7 | Some orders have no items | 775 orders, gone in any join with `order_items` | Revenue and units only count orders with items; order counts come from `orders`. |
| 8 | Some orders have several reviews | 547 orders | The average review score is **per review**, not per order. |
| 9 | "Region" can be the buyer's or the seller's | By customer region: Southeast 68,266 orders; South 14,148; Northeast 9,394; Center-West 5,782; North 1,851 | Region means the **customer's region**; the seller's region is a separate dimension. |
| 10 | Some products have no category | 610 products; 73 categories in English | Products without a category show as uncategorized. |

## Business definitions

| Term | Definition |
|---|---|
| Sale, revenue | Delivered orders, sum of `order_items.price` (no freight), dated by `orders.order_purchase_timestamp` |
| Order count | Delivered orders |
| Customer | A distinct `customer_unique_id` |
| Active customer | A customer with a delivered purchase in the 90 days before the reference date |
| Unit | One row of `order_items` |
| Average order value | Revenue divided by the number of delivered orders |
| Average review score | Average of `order_reviews.review_score`, one value per review |
| Region | The customer's region (`customers.customer_state` joined to `regions`) |
| Today | `reference_date`, 2018-08-31 |
