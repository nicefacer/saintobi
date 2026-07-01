import re
with open(r'C:\Users\User\OneDrive\Desktop\saint obi\AI-SportyBet-Bot-main\AI SportyBet Bot\CSV FILES\debug_page_logged_in.html', 'r', encoding='utf-8') as f:
    content = f.read()

matches = list(re.finditer(r'<div[^>]*data-op="label-prematch"[^>]*>.*?</div>', content, re.DOTALL))
print(f'Found {len(matches)} match rows')
for i, m in enumerate(matches[:3]):
    print(f'\n=== Match {i+1} ===')
    print(m.group()[:2000])
