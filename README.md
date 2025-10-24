[Open the Dashboard](https://staking-analysis-0xe3c44d4d25172ef2e0cdb9e09189a8ca4ed878f4.streamlit.app/)

### How to run it on your own machine

1. Install venv

   ```
   $ python -m venv .venv
   ```

2. Activate venv

   ```
   $ source .venv/bin/activate
   ```

3. Install the requirements

   ```
   $ pip install -r requirements.txt
   ```
4. Run the data fetching scripts

   ```
   $ python get_validator_data.py 0xe3c44d4d25172ef2e0cdb9e09189a8ca4ed878f4 --api-key {YOUR_BC_API_KEY} --out validators.json
   ```
   ```
   $ python flows.py   0xe3c44d4d25172ef2e0cdb9e09189a8ca4ed878f4   --etherscan-api-key {YOUR_ETHSCAN_API_KEY}   --beacon-api-key {YOUR_BC_API_KEY} --out-deposits deposits.json   --out-withdrawals withdrawals.json 
   ```

5. Run the app

   ```
   $ streamlit run streamlit_app.py
   ```
