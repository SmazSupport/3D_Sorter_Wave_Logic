#!/usr/bin/env python3
"""
Processes order files and finds optimal SKU limits for the auto-sorter.
"""

import json
import csv
import os
import glob
from collections import Counter

ORDERDATA_DIR = 'orderdata'
PRODUCT_LOOKUP_PATH = 'lookuptable/product_lookup.csv'
BUNDLE_LOOKUP_PATH = 'lookuptable/bundle_lookup.csv'
ORDER_LIMIT = None

def load_orders(file_path, limit=None):
    with open(file_path, 'r') as f:
        data = json.load(f)
        if limit:
            data = data[:limit]
        
        normalized = []
        for order in data:
            normalized.append({
                'order_id': str(order.get('orderId', order.get('order_id', ''))),
                'items': [
                    {
                        'sku': item.get('sku', ''),
                        'qty': item.get('quantity', item.get('qty', 1))
                    }
                    for item in order.get('items', [])
                ]
            })
        return normalized

def load_lookup_csv(file_path, key_column):
    lookup = {}
    with open(file_path, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        for row in reader:
            key = row[key_column]
            lookup[key] = row
    return lookup

def load_bundle_lookup_csv(file_path):
    bundles = {}
    with open(file_path, 'r', encoding='utf-8-sig') as f:
        reader = csv.DictReader(f)
        for row in reader:
            parent_sku = row['sku']
            comp_skus = row['comp_sku'].split(',')
            comp_qtys = row['comp_qty'].split(',')
            
            if parent_sku not in bundles:
                bundles[parent_sku] = []
            
            for child_sku, qty_str in zip(comp_skus, comp_qtys):
                bundles[parent_sku].append({
                    'sku': child_sku.strip(),
                    'qty': int(qty_str.strip())
                })
    return bundles

def expand_bundles(orders, bundle_lookup):
    processed_orders = []
    for order in orders:
        new_items = []
        for item in order['items']:
            sku = item['sku']
            qty = item['qty']
            
            if not sku:
                continue
            
            is_bundle_candidate = not any(sku.startswith(prefix) for prefix in ['11', '22', '33', '93', '99'])
            
            if is_bundle_candidate and sku in bundle_lookup:
                for child in bundle_lookup[sku]:
                    new_items.append({
                        'sku': child['sku'],
                        'qty': child['qty'] * qty
                    })
            else:
                new_items.append(item)
        
        processed_orders.append({
            'order_id': order['order_id'],
            'items': new_items
        })
    return processed_orders

def identify_sku_batches(orders, threshold=50):
    sku_pattern_counts = Counter()
    for order in orders:
        pattern = tuple(sorted([(item['sku'] or '', item['qty']) for item in order['items']]))
        sku_pattern_counts[pattern] += 1
    
    batch_patterns = {pattern for pattern, count in sku_pattern_counts.items() if count >= threshold}
    
    batch_orders = []
    remaining_orders = []
    
    for order in orders:
        pattern = tuple(sorted([(item['sku'] or '', item['qty']) for item in order['items']]))
        if pattern in batch_patterns:
            batch_orders.append(order)
        else:
            remaining_orders.append(order)
    
    return batch_orders, remaining_orders

def filter_disallowed_skus(orders, product_lookup):
    allowed_orders = []
    disallowed_orders = []
    
    for order in orders:
        has_disallowed = False
        for item in order['items']:
            sku = item['sku']
            if sku in product_lookup:
                autosort_flag = product_lookup[sku].get('autosort', '').strip()
                if autosort_flag not in ('1', 'Y', 'y', 'yes'):
                    has_disallowed = True
                    break
            else:
                has_disallowed = True
                break
        
        if has_disallowed:
            disallowed_orders.append(order)
        else:
            allowed_orders.append(order)
    
    return allowed_orders, disallowed_orders

def filter_by_complexity(orders, max_qty=8):
    simple_orders = []
    complex_orders = []
    
    for order in orders:
        total_qty = sum(item['qty'] for item in order['items'])
        if total_qty <= max_qty:
            simple_orders.append(order)
        else:
            complex_orders.append(order)
    
    return simple_orders, complex_orders

def analyze_sku_limit_tradeoffs(final_pool):
    print("\n" + "="*80)
    print("SKU LIMIT TRADE-OFF ANALYSIS")
    print("="*80)
    
    sku_order_count = Counter()
    for order in final_pool:
        order_skus = {item['sku'] for item in order['items']}
        for sku in order_skus:
            sku_order_count[sku] += 1
    
    sorted_skus = [sku for sku, _ in sku_order_count.most_common()]
    sku_limits = [20, 25, 30, 35, 40, 45, 50, 60, 70, 80, 100]
    results = []
    
    print(f"\nTesting different SKU limits on {len(final_pool)} eligible orders:\n")
    print(f"{'SKU Limit':<12} {'Orders':<10} {'% of Pool':<12} {'Efficiency':<15} {'Marginal Gain':<15}")
    print("-" * 80)
    
    prev_orders = 0
    prev_limit = 0
    best_efficiency = 0
    optimal_limit = 30
    
    for limit in sku_limits:
        if limit > len(sorted_skus):
            break
            
        test_sku_set = set(sorted_skus[:limit])
        fulfillable = [o for o in final_pool if {item['sku'] for item in o['items']}.issubset(test_sku_set)]
        
        marginal_orders = len(fulfillable) - prev_orders
        marginal_skus = limit - prev_limit
        
        if prev_limit > 0:
            efficiency = marginal_orders / marginal_skus
            marginal_text = f"+{marginal_orders} orders"
            efficiency_text = f"{efficiency:.2f} ord/SKU"
            
            if efficiency > best_efficiency:
                best_efficiency = efficiency
                optimal_limit = limit
        else:
            marginal_text = "-"
            efficiency_text = "-"
            efficiency = 0
        
        print(f"{limit:<12} {len(fulfillable):<10} {len(fulfillable)/len(final_pool)*100:>10.1f}%  {efficiency_text:<15} {marginal_text:<15}")
        
        results.append({
            'limit': limit,
            'orders': len(fulfillable),
            'pct': len(fulfillable)/len(final_pool)*100,
            'marginal_orders': marginal_orders if prev_limit > 0 else 0,
            'marginal_skus': marginal_skus if prev_limit > 0 else 0,
            'efficiency': efficiency
        })
        
        prev_orders = len(fulfillable)
        prev_limit = limit
    
    print("\n" + "="*80)
    print(f"🎯 OPTIMAL SKU LIMIT: {optimal_limit} SKUs (Efficiency: {best_efficiency:.2f} orders/SKU)")
    print("="*80)
    
    return results, optimal_limit

def generate_processing_summary(filename, total_orders, batch_orders, disallowed_orders, complex_orders, final_pool, waves, sku_tradeoff_results):
    total_in_waves = sum(len(wave['orders']) for wave in waves)
    total_filtered_out = len(batch_orders) + len(disallowed_orders) + len(complex_orders)
    
    with open(filename, 'w') as f:
        f.write("ORDER PROCESSING SUMMARY\n")
        f.write("=" * 80 + "\n\n")
        f.write(f"Total Orders Loaded:                    {total_orders:>6}\n")
        f.write(f"\nFILTERING BREAKDOWN\n")
        f.write("-" * 80 + "\n")
        f.write(f"SKU-Based Batch Orders (≥50 identical): {len(batch_orders):>6} ({len(batch_orders)/total_orders*100:>5.1f}%)\n")
        f.write(f"Orders with Disallowed SKUs:            {len(disallowed_orders):>6} ({len(disallowed_orders)/total_orders*100:>5.1f}%)\n")
        f.write(f"Complex Orders (>8 items):              {len(complex_orders):>6} ({len(complex_orders)/total_orders*100:>5.1f}%)\n")
        f.write(f"Total Filtered Out:                     {total_filtered_out:>6} ({total_filtered_out/total_orders*100:>5.1f}%)\n")
        f.write(f"\nAUTO-SORTER ELIGIBLE\n")
        f.write("-" * 80 + "\n")
        f.write(f"Orders Eligible for Auto-Sorter:        {len(final_pool):>6} ({len(final_pool)/total_orders*100:>5.1f}%)\n")
        f.write(f"Orders Placed in Waves:                 {total_in_waves:>6} ({total_in_waves/total_orders*100:>5.1f}%)\n")
        f.write(f"Total Waves Created:                    {len(waves):>6}\n")
        if len(waves) > 0:
            avg_orders_per_wave = total_in_waves / len(waves)
            f.write(f"Average Orders per Wave:                {avg_orders_per_wave:>6.1f}\n")
        
        if sku_tradeoff_results:
            f.write("\n" + "=" * 80 + "\n")
            f.write("SKU LIMIT TRADE-OFF ANALYSIS\n")
            f.write("=" * 80 + "\n")
            f.write(f"\nAnalyzing {len(final_pool)} eligible orders with different SKU limits:\n\n")
            f.write(f"{'SKU Limit':<12} {'Orders':<10} {'% of Pool':<12} {'Marginal Gain':<20} {'Efficiency':<15}\n")
            f.write("-" * 80 + "\n")
            
            best_efficiency = 0
            optimal_limit = 25
            for result in sku_tradeoff_results:
                if result.get('efficiency', 0) > best_efficiency:
                    best_efficiency = result['efficiency']
                    optimal_limit = result['limit']
            
            for result in sku_tradeoff_results:
                if result['marginal_skus'] > 0:
                    efficiency = result['efficiency']
                    marginal_text = f"+{result['marginal_orders']} orders (+{result['marginal_skus']} SKUs)"
                    efficiency_text = f"{efficiency:.2f} orders/SKU"
                else:
                    marginal_text = "-"
                    efficiency_text = "-"
                    efficiency = 0
                
                marker = " <-- OPTIMAL" if (result.get('limit') == optimal_limit and abs(efficiency - best_efficiency) < 0.01 and efficiency > 0) else ""
                f.write(f"{result['limit']:<12} {result['orders']:<10} {result['pct']:>10.1f}%  {marginal_text:<20} {efficiency_text:<15}{marker}\n")
            
            f.write(f"\nOPTIMAL SKU LIMIT: {optimal_limit} SKUs (Best Efficiency: {best_efficiency:.2f} orders/SKU)\n")
            f.write("This limit was automatically selected and used for wave creation.\n")
        
        if waves:
            f.write("\n" + "=" * 80 + "\n")
            f.write("ALL SKUs USED ACROSS ALL WAVES\n")
            f.write("=" * 80 + "\n")
            
            global_sku_counts = Counter()
            for wave in waves:
                for order in wave['orders']:
                    for item in order['items']:
                        global_sku_counts[item['sku']] += 1
            
            sorted_skus = sorted(global_sku_counts.items(), key=lambda x: x[1], reverse=True)
            f.write(f"\nTotal Unique SKUs: {len(sorted_skus)}\n\n")
            
            for sku, count in sorted_skus:
                f.write(f"  {sku:<20} {count:>4} orders\n")
            
            f.write("\n" + "=" * 80 + "\n")
            f.write("WAVE DETAILS\n")
            f.write("=" * 80 + "\n")
            for i, wave in enumerate(waves):
                wave_id = f"W2025-10-29-A{i+1}"
                total_items = sum(item['qty'] for order in wave['orders'] for item in order['items'])
                f.write(f"\nWave {i+1}: {wave_id}\n")
                f.write(f"  Orders: {len(wave['orders'])}\n")
                f.write(f"  Unique SKUs: {len(wave['allowed_skus'])}\n")
                f.write(f"  Total Items: {total_items}\n")
                f.write(f"  Avg Items/Order: {total_items/len(wave['orders']):.1f}\n")
                f.write(f"\n  SKUs in this wave:\n")
                skus = sorted(wave['allowed_skus'])
                for j in range(0, len(skus), 4):
                    line_skus = skus[j:j+4]
                    f.write(f"    {', '.join(line_skus)}\n")
    
    print(f"✓ Summary saved to: {filename}")

def process_single_file(json_file, date_identifier, product_lookup, bundle_lookup):
    print(f"\n{'='*80}")
    print(f"PROCESSING: {os.path.basename(json_file)}")
    print(f"{'='*80}\n")
    
    orders = load_orders(json_file, ORDER_LIMIT)
    print(f"Loaded {len(orders)} orders")
    print("-" * 20)
    
    total_orders = len(orders)
    
    print("Step 1: Expanding bundles...")
    processed_orders = expand_bundles(orders, bundle_lookup)
    print(f"Finished expanding bundles. Processed {len(processed_orders)} orders.")
    
    print("Step 2: Identifying SKU-based batches (threshold >= 50)...")
    batch_orders, remaining_after_batching = identify_sku_batches(processed_orders)
    print(f"Found {len(batch_orders)} orders for batching.")
    print(f"{len(remaining_after_batching)} orders remaining.")
    print("-" * 20)
    
    print("Step 3: Filtering out orders with disallowed SKUs...")
    sorter_eligible, disallowed_sku_orders = filter_disallowed_skus(remaining_after_batching, product_lookup)
    print(f"Found {len(disallowed_sku_orders)} orders with disallowed SKUs.")
    print(f"{len(sorter_eligible)} orders are eligible for the sorter.")
    print("-" * 20)
    
    print("Step 4: Filtering out complex orders (total quantity > 8)...")
    final_pool, complex_orders = filter_by_complexity(sorter_eligible)
    print(f"Found {len(complex_orders)} complex orders.")
    print(f"Final sorter-eligible pool contains {len(final_pool)} orders.")
    print("-" * 20)
    
    if not final_pool:
        print("No orders left to form waves. Generating summary...")
        summary_file = f'processing_summary_{date_identifier}.txt'
        generate_processing_summary(
            summary_file, total_orders, batch_orders, disallowed_sku_orders, 
            complex_orders, final_pool, [], []
        )
    else:
        print("Step 5: Analyzing SKU limit trade-offs...")
        sku_tradeoff_results, optimal_sku_limit = analyze_sku_limit_tradeoffs(final_pool)
        
        print(f"\nStep 6: Filtering orders to those fulfillable with {optimal_sku_limit} SKUs...")
        
        sku_order_count = Counter()
        for order in final_pool:
            order_skus = {item['sku'] for item in order['items']}
            for sku in order_skus:
                sku_order_count[sku] += 1
        
        sorted_skus = [sku for sku, _ in sku_order_count.most_common()]
        optimal_sku_set = set(sorted_skus[:optimal_sku_limit])
        
        autosorter_orders = [o for o in final_pool if {item['sku'] for item in o['items']}.issubset(optimal_sku_set)]
        manual_orders = [o for o in final_pool if o not in autosorter_orders]
        
        print(f"  → {len(autosorter_orders)} orders can be fulfilled with {optimal_sku_limit} SKUs")
        print(f"  → {len(manual_orders)} orders will go to manual pick-pack")
        
        print(f"\nStep 7: Building waves with the {optimal_sku_limit} optimal SKUs...")
        print(f"Creating waves of ~100 orders each...")
        
        waves = []
        wave_size = 100
        for i in range(0, len(autosorter_orders), wave_size):
            wave_orders = autosorter_orders[i:i+wave_size]
            waves.append({
                'orders': wave_orders,
                'allowed_skus': sorted(list(optimal_sku_set))
            })
            print(f"  → Wave {len(waves)}: {len(wave_orders)} orders")
        
        print(f"\nBuilt {len(waves)} waves from {len(autosorter_orders)} orders.")
        print("-" * 20)
        
        print("\nStep 8: Generating processing summary...")
        summary_file = f'processing_summary_{date_identifier}.txt'
        generate_processing_summary(
            summary_file, total_orders, batch_orders, disallowed_sku_orders,
            complex_orders, final_pool, waves, sku_tradeoff_results
        )

def main():
    json_files = glob.glob(os.path.join(ORDERDATA_DIR, '*.json'))
    
    if not json_files:
        print(f"No JSON files found in {ORDERDATA_DIR}/")
        print(f"Please place your order JSON files in the {ORDERDATA_DIR}/ directory.")
        return
    
    print(f"Found {len(json_files)} JSON file(s) to process")
    print("=" * 80)
    
    print("Loading lookup tables...")
    product_lookup = load_lookup_csv(PRODUCT_LOOKUP_PATH, 'sku')
    bundle_lookup = load_bundle_lookup_csv(BUNDLE_LOOKUP_PATH)
    print(f"Loaded {len(product_lookup)} products from lookup.")
    print(f"Loaded {len(bundle_lookup)} bundle definitions.")
    print("=" * 80)
    
    for json_file in sorted(json_files):
        filename = os.path.basename(json_file)
        date_part = filename.replace('orders_', '').replace('.json', '')
        
        try:
            process_single_file(json_file, date_part, product_lookup, bundle_lookup)
            print(f"✓ Completed: processing_summary_{date_part}.txt\n")
        except Exception as e:
            print(f"✗ Error processing {filename}: {e}\n")
    
    print(f"{'='*80}")
    print("✓ All files processed!")
    print(f"{'='*80}")

if __name__ == "__main__":
    main()
