import pandas as pd
import numpy as np
import warnings
import difflib

class DataBlock:
    def __init__(self, sheet_name, start_row, start_col, end_row, end_col, data, headers=None):
        self.sheet_name = sheet_name
        self.start_row = start_row
        self.start_col = start_col
        self.end_row = end_row
        self.end_col = end_col
        self.raw_data = data
        self.headers = headers
        self.orientation = 'standard' # or 'transposed'
        self.classification = {} # column_name -> type
        self.normalized_data = None
        self.is_metadata = False # Flag if it's just a title or description

    def __repr__(self):
        return f"<DataBlock sheet={self.sheet_name} range={self.start_row}:{self.end_row} shape={self.raw_data.shape} orientation={self.orientation}>"

class ExcelAgent:
    def __init__(self, filepath):
        self.filepath = filepath
        self.workbook = None
        self.sheets = {}
        self.blocks = []
        self.flattened_data = None

    def load_excel(self):
        print(f"Loading {self.filepath}...")
        try:
            self.workbook = pd.read_excel(self.filepath, sheet_name=None, header=None)
            self.sheet_names = list(self.workbook.keys())
            print(f"Detected sheets: {self.sheet_names}")
        except Exception as e:
            print(f"Error loading file: {e}")
            raise e

    def identify_sheets(self):
        metadata = {}
        for sheet_name, df in self.workbook.items():
            print(f"Analyzing sheet: {sheet_name}")
            metadata[sheet_name] = {'rows': df.shape[0], 'cols': df.shape[1]}
        return metadata

    def find_blocks(self):
        self.blocks = []
        for sheet_name, df in self.workbook.items():
            print(f"Finding blocks in {sheet_name}...")
            # Use dropna to find truly non-empty rows
            # thresh=1 means at least 1 non-NA value
            non_empty_rows = df.dropna(how='all').index.tolist()
            if not non_empty_rows:
                continue

            row_groups = []
            if non_empty_rows:
                current_group = [non_empty_rows[0]]
                for i in range(1, len(non_empty_rows)):
                    if non_empty_rows[i] == non_empty_rows[i-1] + 1:
                        current_group.append(non_empty_rows[i])
                    else:
                        row_groups.append(current_group)
                        current_group = [non_empty_rows[i]]
                row_groups.append(current_group)

            for rows in row_groups:
                sub_df = df.loc[rows]
                non_empty_cols = sub_df.dropna(axis=1, how='all').columns.tolist()

                if not non_empty_cols:
                    continue

                col_groups = []
                if non_empty_cols:
                    current_c_group = [non_empty_cols[0]]
                    for i in range(1, len(non_empty_cols)):
                        if non_empty_cols[i] == non_empty_cols[i-1] + 1:
                            current_c_group.append(non_empty_cols[i])
                        else:
                            col_groups.append(current_c_group)
                            current_c_group = [non_empty_cols[i]]
                    col_groups.append(current_c_group)

                for cols in col_groups:
                    start_row, end_row = rows[0], rows[-1]
                    start_col, end_col = cols[0], cols[-1]

                    block_data = df.iloc[start_row:end_row+1, start_col:end_col+1]

                    # Heuristic: Trim fully empty rows/cols from block_data again just in case
                    block_data = block_data.dropna(how='all', axis=0).dropna(how='all', axis=1)

                    if block_data.empty:
                        continue

                    block = DataBlock(
                        sheet_name=sheet_name,
                        start_row=start_row,
                        start_col=start_col,
                        end_row=end_row,
                        end_col=end_col,
                        data=block_data.copy()
                    )
                    self.blocks.append(block)

    def analyze_block(self, block):
        df = block.raw_data

        # 1. Check if it's too small to be data
        if df.shape[0] < 2 and df.shape[1] < 2:
            block.is_metadata = True
            print(f"  Block {block} marked as metadata (too small).")
            return

        # 2. Determine Orientation
        first_row = df.iloc[0, :]
        first_col = df.iloc[:, 0]

        row_str_ratio = first_row.apply(lambda x: isinstance(x, str)).mean()
        col_str_ratio = first_col.apply(lambda x: isinstance(x, str)).mean()

        time_keywords = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec', 'q1', 'q2', 'q3', 'q4', 'year', 'month']
        # 'date' and 'period' are ambiguous as they appear in headers of standard tables too.
        # So we exclude them from "Time Values" check, but keep them for "Header" check if needed.

        metric_keywords = ['sales', 'revenue', 'cost', 'profit', 'margin', 'stock', 'price', 'amount', 'total', 'value']

        def count_keywords(series, keywords):
            return sum(1 for x in series if isinstance(x, str) and any(k in x.lower() for k in keywords))

        row_time_score = count_keywords(first_row, time_keywords)
        col_metric_score = count_keywords(first_col, metric_keywords)

        is_transposed = False

        # Heuristic 1: If Header Row looks like Time (Jan, Feb) and First Col looks like Metrics -> Transposed
        if row_time_score > 0 and col_metric_score > 0:
             is_transposed = True
             print("    -> Triggered Transpose Heuristic 1 (Time/Metric)")

        # Heuristic 2: If First Col is all strings (Headers) and First Row is NOT all strings (Data) -> Transposed
        # Be careful: A standard table might have ID column (strings) and data rows (numbers).
        # But usually Headers (Row 0) are ALL strings.
        # So if Row 0 is mixed (e.g. Header + Data if we missed the header line? No).
        # If Row 0 has numbers, it's likely not the header row, OR it's a transposed table where Row 0 is a column of data.

        elif col_str_ratio > 0.9 and row_str_ratio < 0.5:
             is_transposed = True
             print("    -> Triggered Transpose Heuristic 2 (String Ratios)")

        # Heuristic 3: Check explicitly if Row 0 is all strings. If so, Standard is very likely.
        elif row_str_ratio > 0.9:
            is_transposed = False

        if is_transposed:
            block.orientation = 'transposed'
            df_transposed = df.T.reset_index(drop=True)
            block.normalized_data = df_transposed
            print(f"  Block {block} detected as TRANSPOSED. Reorienting.")
        else:
            block.orientation = 'standard'
            block.normalized_data = df.reset_index(drop=True)

        # 3. Extract Headers
        df_norm = block.normalized_data
        new_header = df_norm.iloc[0].tolist()
        new_header = [str(h).strip() for h in new_header]

        # Dedup headers
        if len(set(new_header)) != len(new_header):
            seen = {}
            dedup_header = []
            for h in new_header:
                if h in seen:
                    seen[h] += 1
                    dedup_header.append(f"{h}_{seen[h]}")
                else:
                    seen[h] = 0
                    dedup_header.append(h)
            new_header = dedup_header

        df_norm = df_norm[1:]
        df_norm.columns = new_header
        block.normalized_data = df_norm
        block.headers = new_header

        print(f"  Headers: {block.headers}")

        # 4. Classify Columns
        for col in df_norm.columns:
            try:
                numeric_series = pd.to_numeric(df_norm[col], errors='coerce')
                if numeric_series.notnull().sum() > 0:
                    block.classification[col] = 'metric'
                    df_norm.loc[:, col] = numeric_series
                else:
                    try:
                        date_series = pd.to_datetime(df_norm[col], errors='coerce')
                        if date_series.notnull().sum() / len(date_series) > 0.5:
                            block.classification[col] = 'datetime'
                            df_norm.loc[:, col] = date_series
                        else:
                            block.classification[col] = 'dimension'
                    except:
                        block.classification[col] = 'dimension'
            except:
                block.classification[col] = 'dimension'

        # Refine classification
        for col in df_norm.columns:
            if block.classification[col] == 'metric':
                lower_col = col.lower()
                if 'id' in lower_col or 'code' in lower_col or 'year' in lower_col:
                     block.classification[col] = 'dimension'

    def analyze_all_blocks(self):
        print("Analyzing blocks...")
        for block in self.blocks:
            self.analyze_block(block)

    def flatten_data(self):
        print("Flattening data...")
        data_blocks = [b for b in self.blocks if not b.is_metadata and b.normalized_data is not None]

        if not data_blocks:
            print("No data blocks found.")
            return

        canonical_map = {
            'revenue': 'Sales',
            'margin': 'Profit',
            'zone': 'Region',
            'period': 'Date',
            'stock': 'Quantity'
        }

        dfs_to_concat = []

        for block in data_blocks:
            df = block.normalized_data.copy()
            df['_Sheet'] = block.sheet_name
            df['_Origin_Row'] = block.start_row

            new_columns = {}
            for col in df.columns:
                lower_col = col.lower()
                if lower_col in canonical_map:
                    new_columns[col] = canonical_map[lower_col]

            if new_columns:
                print(f"  Mapping headers in {block}: {new_columns}")
                df.rename(columns=new_columns, inplace=True)

            dfs_to_concat.append(df)

        if dfs_to_concat:
            self.flattened_data = pd.concat(dfs_to_concat, ignore_index=True)
            print("Flattening complete. Result shape:", self.flattened_data.shape)
        else:
            print("Nothing to concatenate.")

    def run(self):
        self.load_excel()
        self.identify_sheets()
        self.find_blocks()
        self.analyze_all_blocks()
        self.flatten_data()

    def save_output(self, output_file="flattened_output.csv"):
        if self.flattened_data is not None:
            self.flattened_data.to_csv(output_file, index=False)
            print(f"Saved flattened data to {output_file}")

if __name__ == "__main__":
    agent = ExcelAgent("test_data.xlsx")
    agent.run()
    agent.save_output()
