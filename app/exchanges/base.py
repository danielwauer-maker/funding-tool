from abc import ABC, abstractmethod
from typing import Dict, List, Any


class BaseExchange(ABC):
    name: str

    def __init__(self):
        self.contracts = {}

    @abstractmethod
    async def load_contracts(self):
        pass

    @abstractmethod
    async def fetch_funding_data(self, symbol: str) -> Dict[str, Any]:
        pass

    def normalize_symbol(self, symbol: str) -> str:
        return symbol.upper()

    def match_symbol(self, coin_symbol: str) -> str | None:
        """
        Try to match CoinGecko symbol with exchange contract.
        Handles:
        - 1000PEPEUSDT
        - PEPEUSDT
        - PEPE-USDT-SWAP
        """
        base = coin_symbol.upper()

        for contract in self.contracts:
            c = contract.upper()
            if base in c:
                return contract
        return None