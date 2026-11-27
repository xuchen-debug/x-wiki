.PHONY: help index search ask site serve doctor links stats test clean

help:
	@echo "make index   扫描 vault 建索引"
	@echo "make doctor  环境自检"
	@echo "make links   断链/孤儿体检"
	@echo "make stats   知识库概况"
	@echo "make site    生成静态网站 → site/"
	@echo "make serve   本地起网站（搜索 + 问答）"
	@echo "make test    跑单元测试"
	@echo "make ask     交互式提问"
	@echo "make clean   删除索引（可重建）"

index:
	python3 -m xwiki index

doctor:
	python3 -m xwiki doctor

links:
	python3 -m xwiki links

stats:
	python3 -m xwiki stats

test:
	python3 -m unittest discover -s tests -v

ask:
	@read -p "问题: " q; python3 -m xwiki ask "$$q"

site:
	python3 -m xwiki site --public

serve:
	python3 -m xwiki serve --open --watch

clean:
	rm -rf index
	@echo "索引已删除，跑 make index 重建"
