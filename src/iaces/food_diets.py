"""Conservative recipe-description classification; eggs count as non-veg."""
import csv
import re

ANIMAL = re.compile(r'\b(?:eggs?|yolks?|albumen|beef|veal|pork|ham|bacon|lard|tallow|chicken|turkey|'
                    r'duck|goose|geese|poultry|lamb|mutton|venison|rabbit|bison|game|meat|'
                    r'fish|salmon|tuna|cod|haddock|pollock|tilapia|trout|sardines?|anchov(?:y|ies)|'
                    r'mackerel|herring|halibut|catfish|perch|carp|eel|snapper|swordfish|'
                    r'shrimp|prawns?|crab|lobster|crayfish|clams?|mussels?|oysters?|scallops?|'
                    r'squid|octopus|caviar|shellfish|seafood|gelatins?|sausage|salami|pepperoni|'
                    r'frankfurter|bologna|liver|kidneys?|gizzards?)\b', re.I)
# Whole/simple ingredient families. Prepared products outside these families are
# left unclassified unless their individual recipe ingredients resolve the type.
VEG_START = re.compile(r'^(?:milk|buttermilk|cream|cheese|yogurt|yoghurt|butter|whey|casein|'
                       r'water|salt|sugar|sugars|honey|molasses|syrups?|vinegar|yeast|'
                       r'spices|herbs|baking powder|baking soda|leavening agents|'
                       r'oil|oils|'
                       r'flour|wheat|rice|oats?|oatmeal|barley|rye|millet|sorghum|quinoa|'
                       r'corn|cornmeal|cornstarch|buckwheat|tapioca|semolina|bulgur|couscous|'
                       r'beans|peas|lentils|chickpeas|soybeans|tofu|tempeh|soy|soymilk|'
                       r'nuts|seeds|almonds|peanuts|peanut butter|walnuts|pecans|cashews|pistachios|'
                       r'apples?|apricots?|avocados?|bananas?|berries|blackberries|blueberries|'
                       r'cherries|cranberries|currants|dates|figs|grapes?|grapefruit|guavas?|'
                       r'kiwi|lemons?|limes?|mangoes?|melons?|nectarines?|oranges?|papayas?|'
                       r'peaches|pears?|pineapples?|plums?|prunes?|raisins|raspberries|'
                       r'strawberries|tangerines|watermelon|coconut|fruit|juice|'
                       r'artichokes|asparagus|beets|broccoli|brussels sprouts|cabbage|carrots?|'
                       r'cauliflower|celery|cucumbers?|eggplant|garlic|ginger|kale|leeks|lettuce|'
                       r'mushrooms|okra|onions?|parsnips|peppers?|potatoes?|pumpkin|radishes|'
                       r'spinach|squash|sweet potato|tomatoes?|turnips|yams|zucchini|vegetables|'
                       r'olives|pickles|coffee|tea|cocoa)\b', re.I)


def ingredient_type(description):
    name = description.strip()
    substitute = re.search(r'\b(?:meatless|vegetarian|vegan|imitation)\b', name, re.I)
    if ANIMAL.search(name):
        return 'unclassified' if substitute else 'non_veg'
    if VEG_START.search(name):
        return 'veg'
    return 'unclassified'


def classify_foods(directory, foods):
    """Use all available recipe ingredients, not absence of a meat keyword."""
    ingredients = {}
    path = directory/'input_food.csv'
    if path.is_file():
        with path.open(encoding='utf-8-sig', newline='') as handle:
            for row in csv.DictReader(handle):
                try:
                    food_id = int(row['fdc_id'])
                    amount = float(row.get('gram_weight') or row.get('amount') or 1)
                except (ValueError, KeyError):
                    continue
                if amount <= 0:
                    continue
                ingredients.setdefault(food_id, []).append(ingredient_type(row.get('sr_description') or ''))
    for food_id, item in foods.items():
        recipe = ingredients.get(food_id, [])
        direct = ingredient_type(item['description'])
        if 'non_veg' in recipe or direct == 'non_veg':
            diet = 'non_veg'
        elif recipe and all(value == 'veg' for value in recipe):
            diet = 'veg'
        elif not recipe:
            diet = direct
        else:
            diet = 'unclassified'
        item['diet_type'] = diet
        item['diet_basis'] = 'ingredient descriptions' if recipe else 'food description'
