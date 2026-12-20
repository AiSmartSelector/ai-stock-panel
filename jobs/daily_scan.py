from strategies.engine import scan_all


if __name__ == "__main__":
    result = scan_all()
    print(f"扫描 {result['universe']} 只股票，命中 {result['count']} 条策略信号")
